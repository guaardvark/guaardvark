"""generate_speech: a named voice reaches its engine, and only known voices are sent.

With engine 'auto' the plugin tries Chatterbox first, and Chatterbox has no
voice ids, so a named voice used to be dropped silently. Voice ids are also
checked here because Kokoro reads a value ending in '.pt' as a file to load
and a comma as a blend. A saved voice (clone:<clip>) is Chatterbox's, and the
system voice speaks when no voice is named. The backend HTTP call is faked;
nothing renders.
"""

import pytest

from backend.tools import audio_tools
from backend.tools.audio_tools import STUDIO_URL, GenerateSpeechTool

ANNA = "clone:anna.wav"


@pytest.fixture
def sent(monkeypatch):
    from backend.utils import backend_http

    calls = []

    def fake_request_json(method, path, payload=None, **kwargs):
        calls.append(payload)
        body = {"path": "/srv/x/voice.wav", "duration_s": 1.2, "document_id": 3,
                "meta": {"backend": payload["backend"], "voice": payload.get("voice_id")}}
        return backend_http.BackendResponse(status=200, body=body, data=body)

    monkeypatch.setattr(backend_http, "request_json", fake_request_json)
    # One saved voice and no system voice, whatever this machine has.
    monkeypatch.setattr(audio_tools, "_saved_voices", lambda: [{"id": ANNA, "label": "Anna"}])
    monkeypatch.setattr(audio_tools, "_system_voice", lambda: "")
    return calls


@pytest.mark.parametrize("engine", [None, "auto", "kokoro"])
def test_a_named_voice_is_spoken_by_kokoro(sent, engine):
    kwargs = {"engine": engine} if engine else {}
    res = GenerateSpeechTool().execute(text="Welcome back", voice="am_michael", **kwargs)
    assert res.success, res.error
    assert sent == [{"text": "Welcome back", "backend": "kokoro", "voice_id": "am_michael",
                     "async": True, "queue": True}]
    assert res.output["engine"] == "kokoro" and res.output["voice"] == "am_michael"


def test_no_voice_keeps_the_engine_choice(sent):
    GenerateSpeechTool().execute(text="hi")
    GenerateSpeechTool().execute(text="hi", engine="chatterbox")
    assert sent == [{"text": "hi", "backend": "auto", "async": True, "queue": True},
                    {"text": "hi", "backend": "chatterbox", "async": True, "queue": True}]


def test_chatterbox_with_a_voice_is_refused(sent):
    res = GenerateSpeechTool().execute(text="hi", voice="af_heart", engine="chatterbox")
    assert res.success is False and "Chatterbox has no built-in voices" in res.error
    assert sent == []


@pytest.mark.parametrize("voice", ["/home/user/anything.pt", "af_heart,af_bella", "xyz",
                                   "AF_HEART", "../voices/af_heart"])
def test_only_catalog_voices_are_sent(sent, voice):
    res = GenerateSpeechTool().execute(text="hi", voice=voice, engine="kokoro")
    assert res.success is False and "Unknown voice" in res.error
    assert "af_heart" in res.error and "bm_george" in res.error  # lists the valid ids
    assert sent == []


@pytest.mark.parametrize("engine", [None, "auto", "chatterbox"])
def test_a_saved_voice_is_spoken_by_chatterbox(sent, engine):
    kwargs = {"engine": engine} if engine else {}
    res = GenerateSpeechTool().execute(text="Welcome back", voice=ANNA, **kwargs)
    assert res.success, res.error
    assert sent == [{"text": "Welcome back", "backend": "chatterbox", "voice_id": ANNA,
                     "async": True, "queue": True}]
    assert res.output["engine"] == "chatterbox" and res.output["voice"] == ANNA


def test_kokoro_with_a_saved_voice_is_refused(sent):
    res = GenerateSpeechTool().execute(text="hi", voice=ANNA, engine="kokoro")
    assert res.success is False and "is a saved voice, which Chatterbox clones" in res.error
    assert sent == []


def test_an_unknown_voice_lists_the_saved_voices_by_id_and_name(sent):
    res = GenerateSpeechTool().execute(text="hi", voice="clone:deleted.wav")
    assert res.success is False and "Unknown voice 'clone:deleted.wav'" in res.error
    assert "Saved voices: clone:anna.wav (Anna)." in res.error and "af_heart" in res.error
    assert sent == []


@pytest.mark.parametrize("system, engine, backend, voice", [
    (ANNA, None, "chatterbox", ANNA),
    (ANNA, "chatterbox", "chatterbox", ANNA),
    (ANNA, "kokoro", "kokoro", None),          # Kokoro cannot speak it: its own default
    ("bm_george", None, "kokoro", "bm_george"),
    ("bm_george", "kokoro", "kokoro", "bm_george"),
    ("bm_george", "chatterbox", "chatterbox", None),  # the stock voice was asked for
])
def test_the_system_voice_speaks_when_no_voice_is_named(sent, monkeypatch, system, engine, backend, voice):
    monkeypatch.setattr(audio_tools, "_system_voice", lambda: system)
    GenerateSpeechTool().execute(text="hi", **({"engine": engine} if engine else {}))
    expected = {"text": "hi", "backend": backend, "async": True, "queue": True}
    if voice:
        expected["voice_id"] = voice
    assert sent == [expected]


def test_a_named_voice_wins_over_the_system_voice(sent, monkeypatch):
    monkeypatch.setattr(audio_tools, "_system_voice", lambda: ANNA)
    GenerateSpeechTool().execute(text="hi", voice="am_michael")
    assert sent[0]["voice_id"] == "am_michael" and sent[0]["backend"] == "kokoro"


def test_the_system_voice_is_read_from_the_backend(monkeypatch):
    from backend.utils import backend_http

    asked = []

    def fake_request_json(method, path, payload=None, **kwargs):
        asked.append((method, path))
        body = {"voice": ANNA, "label": "Anna", "stored": ANNA}
        return backend_http.BackendResponse(status=200, body=body, data=body)

    monkeypatch.setattr(backend_http, "request_json", fake_request_json)
    assert audio_tools._system_voice() == ANNA
    assert asked == [("GET", "/api/audio-foundry/system-voice")]


def test_description_states_how_voice_and_engine_combine():
    tool = GenerateSpeechTool()
    text = tool.description + tool.parameters["engine"].description + tool.parameters["voice"].description
    assert "always speaks with Kokoro" in tool.description
    assert "Chatterbox has no voice ids" in tool.description
    assert "Manage models" in tool.description
    assert "Kokoro when voice is set" in text
    # Saved voices are used by id; no clip is cloned from this tool.
    assert "clone:<clip file>" in tool.description and "clone:<clip file>" in tool.parameters["voice"].description
    assert "cannot clone a voice from a clip" in tool.description
    assert "system voice" in tool.description
    assert "reference_clip_path" not in tool.parameters


def test_studio_link_points_at_the_audio_page():
    from pathlib import Path

    app_jsx = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "App.jsx").read_text()
    assert STUDIO_URL == "/audio"
    assert f'path="{STUDIO_URL}"' in app_jsx
