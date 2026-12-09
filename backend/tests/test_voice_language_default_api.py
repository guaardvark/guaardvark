"""Marking a saved voice in My Voices as a language's default (issue #457).

POST /voice-clips/<id>/language-default stores the mark with the saved voice
(its name record, plugins/audio_foundry/backends/saved_voices.py), and
GET /voice-clips lists it, so the voice pickers that read saved voices see it.

Flask's test client against temporary upload folders, behind the real auth
hook. Audio Foundry is never called. No GPU, network or database.
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from flask import Flask

WAV = b"RIFF0000WAVEfmt voice"
BASE = "/api/audio-foundry/voice-clips"


@pytest.fixture
def studio(monkeypatch, tmp_path):
    from backend.api import audio_foundry_api
    from backend.utils import auth_guard

    monkeypatch.setattr(auth_guard, "_local_ips_cache", {"127.0.0.1", "::1", "localhost"})
    monkeypatch.delenv("GUAARDVARK_API_KEY", raising=False)
    app = Flask(__name__)
    app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    app.before_request(auth_guard.check_endpoint_auth)
    app.register_blueprint(audio_foundry_api.audio_foundry_bp)
    return SimpleNamespace(client=app.test_client())


def _upload(client, name, consented=True):
    body = {"file": (io.BytesIO(WAV + name.encode()), name), "name": name}
    if consented:
        body["consent_confirmed"] = "true"
    res = client.post(f"{BASE}/upload", data=body, content_type="multipart/form-data")
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def _mark(client, clip, language="de", default=True):
    return client.post(f"{BASE}/{clip}/language-default", json={"language": language, "default": default})


def _default_for(client):
    return {c["filename"]: c["default_for"] for c in client.get(BASE).get_json()["clips"]}


def test_a_saved_voice_becomes_the_default_and_is_listed_as_it(studio):
    anna = _upload(studio.client, "anna.wav")
    res = _mark(studio.client, anna["filename"], "DE")
    assert res.status_code == 200
    assert res.get_json() == {"defaults": {"de": "clone:anna.wav"}}
    assert _default_for(studio.client)["anna.wav"] == ["de"]


def test_marking_another_voice_moves_the_default_and_clearing_ends_it(studio):
    _upload(studio.client, "anna.wav")
    _upload(studio.client, "ben.wav")
    _mark(studio.client, "anna.wav")
    assert _mark(studio.client, "ben.wav").get_json() == {"defaults": {"de": "clone:ben.wav"}}
    assert _default_for(studio.client) == {"anna.wav": [], "ben.wav": ["de"]}
    assert _mark(studio.client, "ben.wav", default=False).get_json() == {"defaults": {}}


@pytest.mark.parametrize("language", ["xx", "", "deutsch"])
def test_a_language_chatterbox_does_not_speak_is_refused(studio, language):
    _upload(studio.client, "anna.wav")
    assert _mark(studio.client, "anna.wav", language).status_code == 400


def test_the_refusal_does_not_repeat_the_language_sent(studio):
    _upload(studio.client, "anna.wav")
    res = _mark(studio.client, "anna.wav", "<script>alert(1)</script>")
    assert res.status_code == 400
    assert "<script>" not in res.get_data(as_text=True)


def test_a_clip_without_consent_cannot_be_a_default(studio):
    _upload(studio.client, "unasked.wav", consented=False)
    assert _mark(studio.client, "unasked.wav").status_code == 409
    assert _mark(studio.client, "missing.wav").status_code == 404
