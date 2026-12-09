"""Cover my recording (issue #507): the backend's side of a cover request.

POST /api/audio-foundry/generate/music with ``cover_document_id`` forwards the
library recording's file as ``cover_path``; a path the client sends is never
forwarded, and a cover is for ACE-Step 1.5 only. No network, GPU or database:
the plugin is never called and the library lookup is a stand-in.
"""

from __future__ import annotations

import pytest
from flask import Flask


@pytest.fixture
def studio(monkeypatch, tmp_path):
    from backend.api import audio_foundry_api as api
    from backend.services import audio_foundry_models as afm
    from backend.services import media_director

    app = Flask(__name__)
    app.register_blueprint(api.audio_foundry_bp)
    forwarded = []
    monkeypatch.setattr(api, "_proxy_generate",
                        lambda path, data: forwarded.append((path, data)) or ({"job_id": "j1"}, 202))
    monkeypatch.setattr(afm, "missing_parts", lambda model: [])
    monkeypatch.setattr(afm, "generation_block_reason", lambda kind, model=None: None)
    monkeypatch.setattr(media_director, "verbatim_prompts_enabled", lambda: False)
    recording = tmp_path / "uploads" / "Audio" / "take.wav"
    monkeypatch.setattr(api, "_library_song",
                        lambda doc_id: (recording, "take.wav") if doc_id == 7 else None)
    return {"client": app.test_client(), "forwarded": forwarded, "recording": recording}


def _post(studio, **body):
    payload = {"model": "ace-step-1.5", "style_prompt": "death metal", **body}
    return studio["client"].post("/api/audio-foundry/generate/music", json=payload)


def test_the_library_recording_is_forwarded_as_the_cover_source(studio):
    res = _post(studio, cover_document_id=7, cover_strength=0.3, lyrics="la")

    assert res.status_code == 202
    path, sent = studio["forwarded"][-1]
    assert path == "/generate/music"
    assert sent["cover_path"] == str(studio["recording"])
    assert sent["cover_strength"] == 0.3
    assert sent["cover_title"] == "take"
    assert "cover_document_id" not in sent


def test_a_recording_gone_from_the_library_is_refused(studio):
    res = _post(studio, cover_document_id=8)
    assert res.status_code == 404
    assert studio["forwarded"] == []


@pytest.mark.parametrize("model", ["ace-step", "minimax-music3-int8"])
def test_only_ace_step_15_covers(studio, model):
    res = _post(studio, cover_document_id=7, model=model)
    assert res.status_code == 400
    assert "ACE-Step 1.5" in res.get_json()["error"]
    assert studio["forwarded"] == []


def test_a_path_from_the_client_is_never_forwarded(studio):
    res = _post(studio, cover_path="/etc/passwd")
    assert res.status_code == 202
    assert "cover_path" not in studio["forwarded"][-1][1]


def test_a_song_without_a_cover_is_forwarded_as_before(studio):
    _post(studio, lyrics="la", duration_s=30)
    sent = studio["forwarded"][-1][1]
    assert sent == {"model": "ace-step-1.5", "style_prompt": "death metal", "lyrics": "la", "duration_s": 30}
