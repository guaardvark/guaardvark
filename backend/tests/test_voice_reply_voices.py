"""The reply voice chooser lists the engine that will speak, and a stock machine
is told plainly when nothing can.

/text-to-speech tries Audio Foundry (Kokoro) first and falls back to Piper.
/voices used to list Piper voices and report "piper-tts" even while Kokoro
spoke every reply with its default voice, so the chooser changed nothing; and
a Kokoro id reaching the Piper fallback was a 400. No GPU, network or Audio
Foundry process here: the plugin snapshot and the voice packs are faked.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from flask import Flask  # noqa: E402

import backend.api.voice_api as voice_api  # noqa: E402
from backend.services import audio_foundry_models as afm  # noqa: E402


@pytest.fixture(autouse=True)
def no_saved_voices(monkeypatch):
    """This machine's saved voices and system voice stay out of the tests."""
    monkeypatch.setattr(afm, "saved_voice_choices", lambda: [])
    monkeypatch.setattr(voice_api, "_system_voice", lambda: "")


@pytest.fixture
def my_voice(monkeypatch):
    """One saved voice, clone:my-voice.wav, whose clip and consent are in place."""
    monkeypatch.setattr(afm, "saved_voice_choices", lambda: [
        {"id": "clone:my-voice.wav", "label": "My voice", "clip": "my-voice.wav",
         "source": "recorded", "saved_at": None}])
    monkeypatch.setattr(voice_api, "_saved_voice_problem", lambda voice: None)
    return "clone:my-voice.wav"


class _FoundryAnswer:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(voice_api.voice_bp)
    return app.test_client()


@pytest.fixture
def foundry_running(monkeypatch):
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": True, "enabled": True, "status": "running"})


@pytest.fixture
def foundry_off(monkeypatch):
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": False, "status": "stopped"})


@pytest.fixture
def two_kokoro_packs(monkeypatch):
    """Only af_heart and am_michael are in the Hugging Face cache."""
    monkeypatch.setattr(
        afm, "is_hub_cached",
        lambda repo, probe: probe in ("voices/af_heart.pt", "voices/am_michael.pt"),
    )


def test_voices_come_from_kokoro_while_audio_foundry_speaks(client, foundry_running, two_kokoro_packs):
    body = client.get("/api/voice/voices").get_json()
    assert body["engine"] == "kokoro"
    assert [v["id"] for v in body["voices"]] == ["af_heart", "am_michael"]
    assert body["default_voice"] == "af_heart"
    assert body["voices"][0]["name"] == "Heart"
    assert all(v["engine"] == "kokoro" and v["available"] for v in body["voices"])
    assert body["fallback_engine"] == "piper-tts"


def test_voices_fall_back_to_piper_when_the_plugin_is_off(client, foundry_off, monkeypatch):
    monkeypatch.setattr(voice_api, "_kokoro_reply_voices", lambda: pytest.fail("Kokoro must not be consulted"))
    body = client.get("/api/voice/voices").get_json()
    assert body["engine"] == "piper-tts"
    assert set(v["id"] for v in body["voices"]) == set(voice_api.PIPER_VOICES)
    assert all(v["engine"] == "piper-tts" for v in body["voices"])


def test_voices_fall_back_to_piper_when_no_kokoro_pack_is_installed(client, foundry_running, monkeypatch):
    monkeypatch.setattr(afm, "is_hub_cached", lambda repo, probe: False)
    assert client.get("/api/voice/voices").get_json()["engine"] == "piper-tts"


def test_reply_engine_is_kokoro_only_while_the_plugin_runs_with_a_pack(foundry_running, two_kokoro_packs, monkeypatch):
    assert voice_api.reply_tts_engine() == "kokoro"
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": True, "status": "stopped"})
    assert voice_api.reply_tts_engine() == "piper-tts"


def test_a_kokoro_voice_id_is_spoken_by_piper_when_audio_foundry_is_down(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(voice_api, "_try_audio_foundry_voice", lambda *a, **k: None)
    monkeypatch.setattr(voice_api, "_kokoro_voice_for", lambda voice: voice)
    monkeypatch.setattr(voice_api, "_installed_piper_voice", lambda voice: "libritts")
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": "am_michael"})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["voice"] == "libritts"
    assert body["engine"] == "piper-tts-stream"
    assert body["audio_url"].startswith("/api/voice/stream-tts/")


def test_no_voice_installed_is_one_plain_message(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(voice_api, "_try_audio_foundry_voice", lambda *a, **k: None)
    monkeypatch.setattr(voice_api, "_installed_piper_voice", lambda voice: None)
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": "libritts"})
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["code"] == "no_voice_installed"
    assert "Voice Settings" in body["error"] and "Kokoro voice pack" in body["error"]


def _only_piper_voice(monkeypatch, installed):
    """Make exactly one catalog voice's model count as present."""
    wanted = voice_api.PIPER_VOICES[installed]["model"] if installed else None
    monkeypatch.setattr(voice_api, "file_complete", lambda path: bool(wanted) and str(path).endswith(wanted))


def test_status_reports_speech_with_one_installed_piper_voice(client, foundry_off, monkeypatch):
    # A fresh install has the default voice only, not the whole catalog.
    _only_piper_voice(monkeypatch, voice_api.DEFAULT_VOICE)
    body = client.get("/api/voice/status").get_json()
    assert body["text_to_speech"] is True
    assert body["available_voices"] == [voice_api.DEFAULT_VOICE]


def test_status_reports_speech_while_kokoro_speaks_without_any_piper_voice(client, foundry_running, two_kokoro_packs, monkeypatch):
    _only_piper_voice(monkeypatch, None)
    body = client.get("/api/voice/status").get_json()
    assert body["text_to_speech"] is True
    assert "kokoro" in body["engine"]


def test_status_reports_no_speech_when_nothing_can_speak(client, foundry_off, monkeypatch):
    _only_piper_voice(monkeypatch, None)
    assert client.get("/api/voice/status").get_json()["text_to_speech"] is False


def test_saved_voices_are_listed_first_and_chosen_only_while_the_plugin_runs(
        client, foundry_running, two_kokoro_packs, my_voice, monkeypatch):
    body = client.get("/api/voice/voices").get_json()
    assert body["engine"] == "kokoro"
    assert body["voices"][0] == {
        "id": my_voice, "name": "My voice", "engine": "chatterbox", "available": True,
        "description": body["voices"][0]["description"],
    }
    assert [v["id"] for v in body["voices"][1:]] == ["af_heart", "am_michael"]

    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": True, "status": "stopped"})
    body = client.get("/api/voice/voices").get_json()
    assert body["engine"] == "piper-tts"
    assert body["voices"][0]["id"] == my_voice and body["voices"][0]["available"] is False
    # A listed saved voice is not an installed Piper model.
    monkeypatch.setattr(voice_api, "file_complete", lambda path: False)
    assert client.get("/api/voice/voices").get_json()["models_installed"] is False


def test_default_voice_is_the_system_voice_when_it_is_listed(
        client, foundry_running, two_kokoro_packs, my_voice, monkeypatch):
    monkeypatch.setattr(voice_api, "_system_voice", lambda: my_voice)
    assert client.get("/api/voice/voices").get_json()["default_voice"] == my_voice
    monkeypatch.setattr(voice_api, "_system_voice", lambda: "am_michael")
    assert client.get("/api/voice/voices").get_json()["default_voice"] == "am_michael"
    # Chosen but not in the list (its pack is not installed): the engine's default.
    monkeypatch.setattr(voice_api, "_system_voice", lambda: "bf_emma")
    assert client.get("/api/voice/voices").get_json()["default_voice"] == "af_heart"


def test_a_saved_voice_reaches_audio_foundry_as_voice_id(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    spoken = tmp_path / "spoken.wav"
    spoken.write_bytes(b"RIFF")
    sent = {}

    def post(url, json=None, **kwargs):
        sent.update(url=url, json=json)
        return _FoundryAnswer(200, {"path": str(spoken), "duration_s": 1.5, "meta": {"backend": "chatterbox"}})

    monkeypatch.setattr(voice_api.requests, "post", post)
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": my_voice, "stream": True})
    assert resp.status_code == 200, resp.get_json()
    assert sent["url"].endswith("/generate/voice")
    assert sent["json"]["voice_id"] == my_voice
    body = resp.get_json()
    assert body["engine"] == "chatterbox"
    assert body["audio_url"].startswith("/api/voice/audio/narration_")


def test_no_voice_named_speaks_with_the_system_voice(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(voice_api, "_system_voice", lambda: my_voice)
    asked = []
    monkeypatch.setattr(
        voice_api, "_request_audio_foundry_voice",
        lambda text, fmt, folder, voice_id=None: (asked.append(voice_id), (
            {"filename": "narration_x.wav", "engine": "chatterbox"}, None))[1])
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there."})
    assert resp.status_code == 200, resp.get_json()
    assert asked == [my_voice]


def test_a_saved_voice_never_falls_back_to_piper_when_the_plugin_is_stopped(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))

    def refuse_connection(*args, **kwargs):
        raise voice_api.requests.exceptions.ConnectionError("connection refused")

    monkeypatch.setattr(voice_api.requests, "post", refuse_connection)
    monkeypatch.setattr(voice_api, "_installed_piper_voice", lambda voice: pytest.fail("Piper must not speak"))
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": my_voice})
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["code"] == "audio_foundry_not_running"
    assert "My voice" in body["error"] and "not running" in body["error"]


def test_a_withdrawn_saved_voice_says_why(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(voice_api, "_saved_voice_problem",
                        lambda voice: "Voice clip 'my-voice.wav' cannot be cloned: no consent has been recorded for it.")
    monkeypatch.setattr(voice_api.requests, "post", lambda *a, **k: pytest.fail("Audio Foundry must not be asked"))
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": my_voice})
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["code"] == "saved_voice_unavailable"
    assert "no consent has been recorded" in body["error"]


def test_the_plugins_refusal_of_a_saved_voice_is_passed_on(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(voice_api.requests, "post", lambda *a, **k: _FoundryAnswer(
        403, {"detail": "Reference clip 'my-voice.wav' is not in Audio Studio's voice references."}))
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello there.", "voice": my_voice})
    assert resp.status_code == 403
    assert "is not in Audio Studio's voice references" in resp.get_json()["error"]


def test_a_deleted_saved_voice_is_refused_from_disk(monkeypatch, tmp_path):
    # The real check, against an empty references folder.
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.delenv("GUAARDVARK_UPLOAD_DIR", raising=False)
    (tmp_path / "data" / "uploads" / "voice_references").mkdir(parents=True)
    problem = voice_api._saved_voice_problem("clone:gone.wav")
    assert problem and "gone.wav" in problem


def test_narration_in_a_saved_voice_goes_to_audio_foundry_on_either_engine(client, my_voice, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    asked = []
    monkeypatch.setattr(
        voice_api, "_request_audio_foundry_voice",
        lambda text, fmt, folder, voice_id=None: (asked.append(voice_id), (
            {"filename": "narration_x.wav", "engine": "chatterbox"}, None))[1])
    for engine in ("piper", "expressive"):
        resp = client.post("/api/voice/narrate", json={"script": "One. Two.", "voice": my_voice, "engine": engine})
        assert resp.status_code == 200, resp.get_json()
    assert asked == [my_voice, my_voice]

    monkeypatch.setattr(
        voice_api, "_request_audio_foundry_voice",
        lambda *a, **k: (None, {"kind": "unreachable", "message": "refused", "status": None}))
    resp = client.post("/api/voice/narrate", json={"script": "One. Two.", "voice": my_voice})
    assert resp.status_code == 503 and resp.get_json()["code"] == "audio_foundry_not_running"


def test_expressive_narration_speaks_the_picked_audio_foundry_voice(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(afm, "kokoro_voice_ids", lambda: ["af_heart", "bm_george"])
    asked = []
    monkeypatch.setattr(
        voice_api, "_request_audio_foundry_voice",
        lambda text, fmt, folder, voice_id=None: (asked.append(voice_id), (
            {"filename": "narration_x.wav", "engine": "kokoro"}, None))[1])
    for voice in ("bm_george", "libritts"):
        resp = client.post("/api/voice/narrate", json={"script": "One.", "voice": voice, "engine": "expressive"})
        assert resp.status_code == 200, resp.get_json()
    # A Piper id is not one of Audio Foundry's voices: its default speaks.
    assert asked == ["bm_george", None]


def test_fast_narration_accepts_an_audio_foundry_voice_id(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    monkeypatch.setattr(afm, "kokoro_voice_ids", lambda: ["bm_george"])
    monkeypatch.setattr(voice_api, "_installed_piper_voice", lambda voice: None)
    resp = client.post("/api/voice/narrate", json={"script": "One.", "voice": "bm_george"})
    # Past the voice check, stopped only by this fake machine having no Piper voice.
    assert resp.status_code == 503
    resp = client.post("/api/voice/narrate", json={"script": "One.", "voice": "nobody"})
    assert resp.status_code == 400


# ---- a voice that was picked and did not speak is named, with the way to get it ----
def _one_piper_voice(monkeypatch, tmp_path, installed="libritts"):
    monkeypatch.setattr(voice_api, "get_backend_path", lambda: str(tmp_path))
    monkeypatch.setattr(voice_api, "_narrations_dir", lambda: str(tmp_path))
    monkeypatch.setattr(voice_api, "_try_audio_foundry_voice", lambda *a, **k: None)
    monkeypatch.setattr(voice_api, "piper_block_reason", lambda voice: None)
    monkeypatch.setattr(voice_api, "_installed_piper_voice", lambda voice: installed)


def test_an_uninstalled_piper_voice_is_named_with_its_install(client, monkeypatch, tmp_path):
    _one_piper_voice(monkeypatch, tmp_path)
    other = next(v for v in voice_api.PIPER_VOICES if v != "libritts")
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": other}).get_json()
    note = body["substituted"]
    assert body["voice"] == "libritts"
    assert note["reason"] == "voice_not_installed"
    assert note["picked"] == other and note["used"] == "libritts"
    assert note["install"] == {"type": "piper", "voice_id": other}
    assert voice_api.PIPER_VOICES[other]["name"] in note["message"]


def test_a_kokoro_voice_spoken_by_piper_names_the_plugin_to_start(client, monkeypatch, tmp_path):
    _one_piper_voice(monkeypatch, tmp_path)
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": "af_heart"}).get_json()
    note = body["substituted"]
    assert note["reason"] == "engine_not_running"
    assert note["install"] == {"type": "plugin", "plugin": "audio_foundry"}
    assert "Audio Foundry" in note["message"]


def test_the_picked_voice_speaking_carries_no_note(client, monkeypatch, tmp_path):
    _one_piper_voice(monkeypatch, tmp_path)
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": "libritts"}).get_json()
    assert "substituted" not in body
    # No voice picked: the engine's default is what was asked for.
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello"}).get_json()
    assert "substituted" not in body


def test_a_piper_voice_spoken_by_kokoro_is_named(client, monkeypatch, tmp_path):
    monkeypatch.setattr(voice_api, "_narrations_dir", lambda: str(tmp_path))
    monkeypatch.setattr(
        voice_api, "_try_audio_foundry_voice",
        lambda *a, **k: {"filename": "reply.wav", "engine": "kokoro"})
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": "libritts"}).get_json()
    assert body["substituted"]["reason"] == "kokoro_speaks"
    assert "install" not in body["substituted"]
    body = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": "af_heart"}).get_json()
    assert "substituted" not in body


def test_a_streamed_reply_carries_the_note_in_a_header(client, monkeypatch, tmp_path):
    monkeypatch.setattr(voice_api, "_narrations_dir", lambda: str(tmp_path))
    monkeypatch.setattr(voice_api, "_open_audio_foundry_stream", lambda text, voice: iter([b"RIFF"]))
    resp = client.post("/api/voice/text-to-speech", json={"text": "Hello", "voice": "libritts", "stream": True})
    assert resp.mimetype == "audio/wav"
    assert '"reason": "kokoro_speaks"' in resp.headers["X-Voice-Substituted"]
