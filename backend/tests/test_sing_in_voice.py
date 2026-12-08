""""Sing it in my voice" is experimental and off until switched on.

The backend's side of it: the switch, the start route's refusals (switched off,
a voice without consent, a song outside the library, the separator not
installed), what is forwarded to Audio Foundry, and the separator as an
optional Install fetched from the address its catalog names. No network, GPU
or database: the plugin is never called, the settings table is a dict, and the
download is a few bytes served by a stand-in for requests.get.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from flask import Flask

from backend.services import audio_foundry_models as afm
from backend.services import sing_in_voice

ROOT = Path(__file__).resolve().parents[2]
CATALOG = json.loads((ROOT / "plugins" / "audio_foundry" / "backends" / "hdemucs_high_files.json").read_text())
SEPARATOR = "hdemucs-high"
WEIGHTS = "hdemucs_high_trained.pt"
VOICE = "clone:my-voice.wav"


def _entry():
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == SEPARATOR)


@pytest.fixture(autouse=True)
def _clean_state():
    afm.reset_download_state()
    yield
    afm.reset_download_state()


@pytest.fixture
def settings(monkeypatch):
    """The settings table as a dict."""
    from backend.utils import settings_utils

    store: dict = {}

    def get_setting(key, default=None, cast=str):
        if key not in store:
            return default
        return store[key].lower() == "true" if cast is bool else cast(store[key])

    monkeypatch.setattr(settings_utils, "get_setting", get_setting)
    monkeypatch.setattr(settings_utils, "save_setting", lambda key, value: store.__setitem__(key, value))
    return store


@pytest.fixture
def small(tmp_path, monkeypatch):
    """REPO_ROOT in tmp_path, and a catalog whose one file is a few bytes."""
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    data = b"hybrid demucs weights"
    cat = copy.deepcopy(CATALOG)
    cat["file_details"][WEIGHTS].update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    real = afm.load_voice_catalog
    monkeypatch.setattr(afm, "load_voice_catalog", lambda rel: cat if rel == afm.HDEMUCS_CATALOG else real(rel))
    folder = tmp_path / cat["local_dir"] / "checkpoints"

    def place():
        folder.mkdir(parents=True, exist_ok=True)
        (folder / WEIGHTS).write_bytes(data)

    return folder, place, data


@pytest.fixture
def studio(monkeypatch, tmp_path, settings, small):
    """The blueprint in a bare app, a song and two clips in its uploads folder
    (one with consent), and what the start route forwards to the plugin."""
    from backend.api import audio_foundry_api

    uploads = tmp_path / "uploads"
    app = Flask(__name__)
    app.config["UPLOAD_FOLDER"] = str(uploads)
    app.register_blueprint(audio_foundry_api.audio_foundry_bp)
    forwarded = []

    def fake_generate(path, data):
        forwarded.append((path, data))
        return {"mode": "async", "job_id": "j1", "status": "queued"}, 202

    monkeypatch.setattr(audio_foundry_api, "_proxy_generate", fake_generate)
    refs = uploads / "voice_references"
    refs.mkdir(parents=True)
    (refs / "my-voice.wav").write_bytes(b"RIFF0000WAVEfmt voice")
    afm.voice_consent().write_record(refs / "my-voice.wav", source="audio_studio")
    (refs / "unasked.wav").write_bytes(b"RIFF0000WAVEfmt other")
    song = uploads / "Audio" / "song.wav"
    song.parent.mkdir(parents=True)
    song.write_bytes(b"RIFF0000WAVEfmt song")
    return {"client": app.test_client(), "forwarded": forwarded, "song": song, "api": audio_foundry_api}


def _start(studio, **body):
    payload = {"song_path": str(studio["song"]), "voice_id": VOICE, **body}
    return studio["client"].post("/api/audio-foundry/sing", json=payload)


def _switch_on(studio):
    res = studio["client"].post("/api/audio-foundry/sing/setting", json={"enabled": True})
    assert res.status_code == 200 and res.get_json()["enabled"] is True


# ---- the switch ----------------------------------------------------------------------
def test_it_is_off_until_switched_on(settings):
    assert sing_in_voice.enabled() is False
    assert sing_in_voice.set_enabled(True) is True
    assert settings == {sing_in_voice.SETTING_KEY: "true"}
    assert sing_in_voice.set_enabled(False) is False


def test_the_start_route_refuses_while_it_is_off(studio):
    res = _start(studio)
    assert res.status_code == 403
    body = res.get_json()
    assert body["feature_disabled"] is True and "Settings" in body["error"]
    assert studio["forwarded"] == []


def test_the_setting_route_reports_and_switches(studio):
    client = studio["client"]
    state = client.get("/api/audio-foundry/sing/setting").get_json()
    assert state == {"enabled": False, "installed": False, "install": {"id": SEPARATOR, "name": "Hybrid Demucs"}}
    assert client.post("/api/audio-foundry/sing/setting", json={"enabled": "yes"}).status_code == 400
    assert client.post("/api/audio-foundry/sing/setting", json={}).status_code == 400
    _switch_on(studio)
    assert client.get("/api/audio-foundry/sing/setting").get_json()["enabled"] is True
    off = client.post("/api/audio-foundry/sing/setting", json={"enabled": False})
    assert off.get_json()["enabled"] is False
    assert _start(studio).status_code == 403


# ---- the start route, switched on ----------------------------------------------------
def test_a_voice_without_consent_is_refused_before_the_plugin(studio, small):
    small[1]()
    _switch_on(studio)
    res = _start(studio, voice_id="clone:unasked.wav")
    assert res.status_code == 403 and res.get_json()["needs_consent"] is True
    assert "no consent has been recorded" in res.get_json()["error"]
    gone = _start(studio, voice_id="clone:deleted.wav")
    assert gone.status_code == 403 and gone.get_json()["needs_consent"] is True
    assert studio["forwarded"] == []


def test_a_built_in_voice_cannot_sing(studio, small):
    small[1]()
    _switch_on(studio)
    for voice in ("af_heart", "", None, "clone:"):
        res = _start(studio, voice_id=voice)
        assert res.status_code == 400 and "saved voices" in res.get_json()["error"]
    assert studio["forwarded"] == []


def test_a_song_outside_the_uploads_folder_is_refused(studio, small, tmp_path):
    small[1]()
    _switch_on(studio)
    private = tmp_path / "home" / "private.wav"
    private.parent.mkdir()
    private.write_bytes(b"RIFF")
    for path in (str(private), "../../home/private.wav", "/etc/hostname"):
        res = _start(studio, song_path=path)
        assert res.status_code == 400, path
        assert "must be a file in the library" in res.get_json()["error"]
    assert _start(studio, song_path="").status_code == 400
    assert studio["forwarded"] == []


def test_a_song_is_named_by_its_library_document(studio, small, monkeypatch):
    small[1]()
    _switch_on(studio)
    api = studio["api"]
    monkeypatch.setattr(api, "_library_song",
                        lambda doc_id: (studio["song"], "Road Song.wav") if doc_id == 7 else None)
    assert studio["client"].post("/api/audio-foundry/sing",
                                 json={"document_id": 8, "voice_id": VOICE}).status_code == 404
    res = studio["client"].post("/api/audio-foundry/sing",
                                json={"document_id": 7, "voice_id": VOICE, "keep_melody": False})
    assert res.status_code == 202 and res.get_json()["job_id"] == "j1"
    assert studio["forwarded"] == [("/generate/sing", {
        "song_path": str(studio["song"]), "voice_id": VOICE, "keep_melody": False, "title": "Road Song"})]


def test_the_melody_is_kept_unless_asked_otherwise(studio, small):
    small[1]()
    _switch_on(studio)
    assert _start(studio).status_code == 202
    path, sent = studio["forwarded"][0]
    assert path == "/generate/sing"
    assert sent == {"song_path": str(studio["song"]), "voice_id": VOICE, "keep_melody": True}


def test_before_the_separator_is_installed_the_route_names_the_install(studio):
    _switch_on(studio)
    res = _start(studio)
    assert res.status_code == 400
    body = res.get_json()
    assert body["needs_install"] == SEPARATOR
    assert body["error"].startswith(f"Hybrid Demucs is not installed (missing {WEIGHTS})")
    assert "Manage models" in body["error"]
    assert studio["forwarded"] == []


# ---- the separator in Manage models --------------------------------------------------
def test_the_entry_is_one_optional_file_from_the_catalogs_address():
    entry = _entry()
    assert entry["hf_repo"] is None and entry["direct_download"] is True
    assert entry["local_weights"] is True and entry["optional"] is True and not entry["gated"]
    assert entry["required_files_catalog"] == afm.HDEMUCS_CATALOG
    assert afm.required_hub_files(entry) == CATALOG["files"] == [WEIGHTS] == [entry["probe_file"]]
    assert round(CATALOG["file_details"][WEIGHTS]["bytes"] / 1024**3, 2) == entry["size_gb"]
    assert entry["id"] == sing_in_voice.SEPARATOR_MODEL_ID
    assert SEPARATOR not in afm.MUSIC_DEFAULT_ORDER and SEPARATOR not in afm.FX_DEFAULT_ORDER


def test_manage_models_lists_it_only_while_the_feature_is_on(settings, small, monkeypatch):
    monkeypatch.setattr(afm, "_minimax_row", lambda: {"id": afm.MINIMAX_MUSIC3_ID, "installed": False})
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": False, "status": "stopped"})
    monkeypatch.setattr(afm, "is_hub_cached", lambda repo, probe: False)
    monkeypatch.setattr(afm, "venv_has_package", lambda name: None)
    assert SEPARATOR not in [m["id"] for m in afm.list_models()["models"]]
    sing_in_voice.set_enabled(True)
    rows = {m["id"]: m for m in afm.list_models()["models"]}
    row = rows[SEPARATOR]
    assert row["installed"] is False and row["optional"] is True and row["missing_files"] == [WEIGHTS]
    assert row["license"] == "MIT (model code)" and "no separate license" in row["license_note"]
    assert row["vram_note"] == "Holds on the GPU while loaded: 2.9 GB at peak, measured on a 16 GB card."


def _serving(monkeypatch, body: bytes, status: int = 200):
    """requests.get answering every address with ``body``; returns the addresses asked."""
    import requests

    asked = []

    class Response:
        status_code = status

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            if status >= 400:
                raise requests.HTTPError(f"{status} Server Error")

        def iter_content(self, chunk_size=1):
            for i in range(0, len(body), 8):
                yield body[i:i + 8]

    def get(url, **kw):
        asked.append((url, kw.get("stream")))
        return Response()

    monkeypatch.setattr(requests, "get", get)
    return asked


def _install():
    with afm._download_lock:
        afm._download_state.update({"epoch": 5, "is_downloading": True})
    afm._run_install(_entry(), 5)
    return afm._download_state


def test_install_fetches_the_file_into_the_checkpoints_folder(small, monkeypatch):
    folder, _, data = small
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    asked = _serving(monkeypatch, data)
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download",
                        lambda **kw: pytest.fail("a direct download does not ask Hugging Face"))

    state = _install()

    assert state["status"] == "completed", state
    assert asked == [(CATALOG["file_details"][WEIGHTS]["url"], True)]
    assert (folder / WEIGHTS).read_bytes() == data
    assert sorted(p.name for p in folder.iterdir()) == [WEIGHTS]
    assert afm.missing_parts(SEPARATOR) == []


def test_a_download_that_is_not_the_recorded_file_is_never_installed(small, monkeypatch):
    folder, _, data = small
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    _serving(monkeypatch, b"x" * len(data))

    state = _install()

    assert state["status"] == "failed"
    assert WEIGHTS in state["error"] and "not the file this install expects" in state["error"]
    assert list(folder.iterdir()) == [], "neither the file nor its .part is left"
    assert afm.missing_parts(SEPARATOR) == [WEIGHTS]


def test_a_refused_download_fails_with_its_address(small, monkeypatch):
    folder, _, data = small
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    _serving(monkeypatch, b"", status=503)

    state = _install()

    assert state["status"] == "failed"
    assert CATALOG["file_details"][WEIGHTS]["url"] in state["error"] and "Hugging Face" not in state["error"]
    assert list(folder.iterdir()) == []


def test_an_installed_file_is_not_fetched_again(small, monkeypatch):
    _, place, data = small
    place()
    asked = _serving(monkeypatch, data)
    payload, status = afm.start_download(SEPARATOR)
    assert status == 200 and payload["already_installed"] is True
    assert asked == []
