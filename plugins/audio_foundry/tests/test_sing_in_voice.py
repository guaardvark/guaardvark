"""POST /generate/sing: a song's vocal re-sung in a saved voice, as a job.

What is refused before a job is queued (a song outside the library, a voice
that is not a saved one, a clip without consent, a part that is not
installed), what a job leaves behind, and how the dispatcher arbitrates the
card for it. No GPU, network or model: voice_sing.sing_in_voice is replaced by
a stand-in that writes the files the real one names, so these tests say
nothing about how a song sounds.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import service.app as app_module  # noqa: E402
import service.dispatcher as dispatcher_module  # noqa: E402
from backends import sing_in_voice, voice_consent, voice_sing  # noqa: E402
from backends.base import GenerationCancelled  # noqa: E402
from backends.hub_weights import INSTALL_HINT, WeightsNotInstalled  # noqa: E402
from service.dispatcher import Dispatcher, GpuBusy  # noqa: E402
from service.jobs import JobManager  # noqa: E402
from service.registration import sung_display_name  # noqa: E402

client = TestClient(app_module.app, base_url="http://127.0.0.1:8206")

VOICE = "clone:my-voice.wav"
# The real check; the ``library`` fixture answers for it.
_require_separator = sing_in_voice.require_separator
CATALOG = json.loads((PLUGIN_ROOT / "backends" / "hdemucs_high_files.json").read_text(encoding="utf-8"))


def _audio(path: Path, data: bytes = b"RIFF0000WAVEfmt song") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def library(tmp_path, monkeypatch):
    """An uploads folder holding a song, a saved voice with consent and a clip
    without; an output folder; and every installable part reported present."""
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("GUAARDVARK_UPLOAD_DIR", str(uploads))
    song = _audio(uploads / "Audio" / "song.wav")
    voice = _audio(uploads / "voice_references" / "my-voice.wav", b"RIFF0000WAVEfmt voice")
    voice_consent.write_record(voice, source="test")
    _audio(uploads / "voice_references" / "unasked.wav", b"RIFF0000WAVEfmt other")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(app_module, "_out_dir", out)
    monkeypatch.setattr(app_module, "_jobs", JobManager(runner=app_module._job_runner, jobs_dir=tmp_path / "jobs"))
    monkeypatch.setattr(sing_in_voice, "require_separator", lambda: tmp_path / "weights.pt")
    monkeypatch.setattr(sing_in_voice, "require_converter", lambda: None)
    monkeypatch.setattr(sing_in_voice, "require_melody_step", lambda: None)
    # The card's real free memory must not decide how long a test waits, and
    # choosing a device must not import torch.
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: None)
    monkeypatch.setattr(sing_in_voice, "_cuda_available", lambda: False)
    return {"song": song, "voice": voice, "out": out, "uploads": uploads, "tmp": tmp_path}


def _stand_in(seen: list):
    """voice_sing.sing_in_voice's contract without the models: the four files
    it names, its progress steps, and its result dict."""
    def sing(song_path, reference_clip_path, out_dir, *, separator_weights, name, device, keep_melody, progress):
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        paths = {key: out / f"{name}{suffix}.wav" for key, suffix in (
            ("song", ""), ("vocal", "_vocal"), ("original_vocal", "_original_vocal"), ("backing", "_backing"))}
        for path in paths.values():
            path.write_bytes(b"RIFFsung")
        progress("separate", 1.0)
        progress("convert", 1.0)
        if keep_melody:
            progress("melody", 0.0)
        progress("done", 1.0)
        seen.append({"song": str(song_path), "clip": str(reference_clip_path), "weights": str(separator_weights),
                     "keep_melody": keep_melody, "work": out})
        return {
            "paths": {key: str(path) for key, path in paths.items()},
            "sample_rate": 44100, "duration_s": 2.5, "melody_kept": keep_melody,
            "melody_octaves": 0 if keep_melody else None, "timings": {"separate_s": 0.1, "convert_s": 0.2},
        }
    return sing


def _finished(job_id: str, timeout_s: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def _post(library, **body):
    payload = {"song_path": str(library["song"]), "voice_id": VOICE, "register": False, **body}
    return client.post("/generate/sing", json=payload)


# ---- the song ------------------------------------------------------------------------
def test_a_song_outside_the_library_is_refused_whether_or_not_it_exists(library):
    private = _audio(library["tmp"] / "home" / "private.wav")
    for path in (str(private), str(library["tmp"] / "home" / "absent.wav"), "/etc/hostname"):
        r = _post(library, song_path=path)
        assert r.status_code == 400, path
        assert "must be a file in the library" in r.json()["detail"]
    assert client.get("/jobs").json()["jobs"] == []


def test_dot_dot_and_a_link_out_of_the_library_are_refused(library):
    private = _audio(library["tmp"] / "home" / "private.wav")
    climbing = str(library["uploads"] / "Audio" / ".." / ".." / "home" / "private.wav")
    assert _post(library, song_path=climbing).status_code == 400
    link = library["uploads"] / "Audio" / "linked.wav"
    os.symlink(private, link)
    assert _post(library, song_path=str(link)).status_code == 400


def test_a_relative_path_a_missing_file_and_a_non_audio_file_are_refused(library):
    assert "full path" in _post(library, song_path="song.wav").json()["detail"]
    missing = _post(library, song_path=str(library["uploads"] / "Audio" / "gone.wav"))
    assert missing.status_code == 400 and "is not in the library" in missing.json()["detail"]
    notes = library["uploads"] / "notes.txt"
    notes.write_text("words")
    refused = _post(library, song_path=str(notes))
    assert refused.status_code == 400 and "is not an audio file" in refused.json()["detail"]


def test_a_song_in_the_output_folder_is_accepted(library, monkeypatch):
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in([]))
    made = _audio(library["out"] / "made.wav")
    r = _post(library, song_path=str(made))
    assert r.status_code == 202, r.text
    assert _finished(r.json()["job_id"])["status"] == "done"


# ---- the voice -----------------------------------------------------------------------
def test_only_a_saved_voice_can_sing(library):
    r = _post(library, voice_id="af_heart")
    assert r.status_code == 400 and "Only a saved voice can sing" in r.json()["detail"]


def test_a_clip_without_a_consent_record_is_refused(library):
    r = _post(library, voice_id="clone:unasked.wav")
    assert r.status_code == 403 and "no consent has been recorded" in r.json()["detail"]
    gone = _post(library, voice_id="clone:deleted.wav")
    assert gone.status_code == 403
    assert client.get("/jobs").json()["jobs"] == []


def test_consent_withdrawn_while_the_job_waited_fails_the_job(library, monkeypatch):
    seen: list = []
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in(seen))
    voice_consent.remove_record(library["voice"])
    with pytest.raises(voice_consent.ConsentRequired):
        app_module._run_sing({"song_path": str(library["song"]), "voice_id": VOICE}, None, None)
    assert seen == []


# ---- what must be installed ----------------------------------------------------------
def test_missing_separator_weights_are_refused_with_the_install_hint(library, monkeypatch):
    monkeypatch.setattr(sing_in_voice, "require_separator", _require_separator)
    monkeypatch.setattr(sing_in_voice, "_REPO_ROOT", library["tmp"] / "empty-checkout")
    r = _post(library)
    assert r.status_code == 409
    assert client.get("/jobs").json()["jobs"] == []
    detail = r.json()["detail"]
    assert detail.startswith("Hybrid Demucs is not installed on this machine (missing hdemucs_high_trained.pt)")
    assert detail.endswith(INSTALL_HINT)


def test_weights_cut_short_are_not_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(sing_in_voice, "_REPO_ROOT", tmp_path)
    path = sing_in_voice.separator_weights()
    assert path == tmp_path / "data" / "models" / "hdemucs-high" / "checkpoints" / "hdemucs_high_trained.pt"
    _audio(path, b"PK\x03\x04 the front of a download")
    with pytest.raises(WeightsNotInstalled, match="Hybrid Demucs is not installed"):
        sing_in_voice.require_separator()


def test_missing_chatterbox_weights_are_refused(library, monkeypatch):
    def absent():
        raise WeightsNotInstalled(f"Singing in a saved voice: weights are not on this machine. {INSTALL_HINT}")

    monkeypatch.setattr(sing_in_voice, "require_converter", absent)
    r = _post(library)
    assert r.status_code == 409 and INSTALL_HINT in r.json()["detail"]


def test_without_the_vocoder_package_only_the_melody_step_is_refused(library, monkeypatch):
    def absent():
        raise sing_in_voice.MelodyStepUnavailable("Keeping the original melody needs the 'pyworld' package")

    monkeypatch.setattr(sing_in_voice, "require_melody_step", absent)
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in([]))
    r = _post(library)
    assert r.status_code == 409 and "pyworld" in r.json()["detail"]
    without = _post(library, keep_melody=False)
    assert without.status_code == 202, without.text
    assert _finished(without.json()["job_id"])["status"] == "done"


def test_a_missing_vocoder_import_is_named_not_raised_as_is(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyworld", None)
    with pytest.raises(sing_in_voice.MelodyStepUnavailable, match="pyworld"):
        sing_in_voice.require_melody_step()


# ---- the job -------------------------------------------------------------------------
def test_a_job_files_the_song_and_removes_the_stems(library, monkeypatch):
    seen: list = []
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in(seen))
    r = _post(library, title="Road Song")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["mode"] == "async" and body["poll_url"] == f"/jobs/{body['job_id']}"

    job = _finished(body["job_id"])
    assert job["status"] == "done", job
    assert job["intent"] == "sing" and job["progress"] == {"current": 100, "total": 100, "stage": "done"}
    result = job["result"]
    filed = Path(result["path"])
    assert filed.parent == library["out"] and filed.read_bytes() == b"RIFFsung"
    assert result["duration_s"] == 2.5 and result["sample_rate"] == 44100
    assert result["document_id"] is None, "register: false keeps it out of the library"
    assert result["meta"]["backend"] == "voice_sing" and result["meta"]["voice_id"] == VOICE
    assert result["meta"]["source_song"] == "song.wav" and result["meta"]["melody_kept"] is True
    # The clip that sings is the consented one, by its real path.
    assert seen[0]["clip"] == str(library["voice"].resolve()) and seen[0]["keep_melody"] is True
    assert not seen[0]["work"].exists()
    assert [p.name for p in library["out"].iterdir() if p.is_file()] == [filed.name]


def test_the_result_is_registered_under_the_song_and_voice_names(library, monkeypatch):
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in([]))
    registered = []

    def register(result, **kw):
        registered.append(kw)
        return {"id": 41}

    monkeypatch.setattr(app_module, "register_output", register)
    r = client.post("/generate/sing", json={"song_path": str(library["song"]), "voice_id": VOICE, "title": "Road Song"})
    job = _finished(r.json()["job_id"])
    assert job["result"]["document_id"] == 41
    assert registered[0]["folder"] == "Audio" and registered[0]["subfolder"] is None
    assert registered[0]["filename"] == "Road Song (sung by my-voice).wav"


def test_display_names_hold_no_path_characters():
    assert sung_display_name("a/b: c?", "Dr. Ruby", ".wav") == "a b c (sung by Dr. Ruby).wav"
    assert sung_display_name("", "", ".wav") == "Song (sung).wav"


def test_progress_crosses_the_steps_as_one_bar(library, monkeypatch):
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in([]))
    ticks = []
    sing_in_voice.run(library["song"], library["voice"], library["out"], voice_id=VOICE, voice_label="my-voice",
                      progress_cb=lambda *a: ticks.append(a))
    assert ticks == [(4, 100, "separate"), (17, 100, "convert"), (17, 100, "melody"), (100, 100, "done")]


def test_a_cancel_stops_at_the_next_step_and_leaves_nothing(library, monkeypatch):
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in([]))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(GenerationCancelled) as raised:
        sing_in_voice.run(library["song"], library["voice"], library["out"], voice_id=VOICE,
                          voice_label="my-voice", cancel_event=cancel)
    # The models live in the frames a traceback keeps; a cancel carries none of them.
    frames = []
    tb = raised.value.__traceback__
    while tb is not None:
        frames.append(tb.tb_frame.f_code.co_name)
        tb = tb.tb_next
    assert "sing" not in frames
    assert [p for p in library["out"].rglob("*") if p.is_file()] == []


def test_a_failure_keeps_its_type_and_leaves_nothing(library, monkeypatch):
    def failing(*a, **kw):
        Path(a[2]).mkdir(parents=True)
        (Path(a[2]) / "half.wav").write_bytes(b"RIFF")
        raise RuntimeError("CUDA out of memory. Tried to allocate")

    monkeypatch.setattr(voice_sing, "sing_in_voice", failing)
    job = _finished(_post(library).json()["job_id"])
    assert job["status"] == "error" and job["error_kind"] == "oom"
    assert job["error"].startswith("RuntimeError: CUDA out of memory")
    assert [p for p in library["out"].rglob("*") if p.is_file()] == []


# ---- the card ------------------------------------------------------------------------
def _orch():
    orch = MagicMock()
    orch.enabled = True
    orch.gpu_holder.return_value = None
    orch.reserve_vram.return_value = ("granted", "")
    return orch


def test_a_transient_task_reserves_its_slot_and_drops_it_afterwards(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: None)
    orch = _orch()
    d = Dispatcher(orchestrator=orch)
    order = []
    orch.reserve_vram.side_effect = lambda *a, **kw: order.append("request") or ("granted", "")
    orch.mark_loaded.side_effect = lambda *a, **kw: order.append("mark_loaded")
    orch.evict.side_effect = lambda *a, **kw: order.append("evict")

    assert d.run_transient("sing", 2900, lambda: order.append("work") or "sung") == "sung"

    assert order == ["request", "mark_loaded", "work", "evict"]
    orch.reserve_vram.assert_called_once_with("audio_foundry:sing", 2900, 70, exclusive=False)
    orch.evict.assert_called_once_with("audio_foundry:sing")
    orch.release.assert_not_called()


def test_the_slot_is_dropped_when_the_work_fails(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: None)
    orch = _orch()
    d = Dispatcher(orchestrator=orch)

    def work():
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        d.run_transient("sing", 2900, work)
    orch.evict.assert_called_once_with("audio_foundry:sing")


def test_a_transient_task_waits_for_a_render_only_while_the_card_is_short(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_GPU_WAIT_POLL_S", 0)
    orch = _orch()
    orch.gpu_holder.return_value = "video_render:batch_1"
    d = Dispatcher(orchestrator=orch)

    # Room for it beside the render: it runs.
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 2900 + dispatcher_module._HEADROOM_MB)
    assert d.run_transient("sing", 2900, lambda: "sung") == "sung"

    # No room, and the render does not end within the wait: refused, nothing reserved.
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 1000)
    orch = _orch()
    orch.gpu_holder.return_value = "video_render:batch_1"
    d = Dispatcher(orchestrator=orch)
    d.gpu_wait_s = 0
    ran = []
    with pytest.raises(GpuBusy, match="video_render:batch_1"):
        d.run_transient("sing", 2900, lambda: ran.append(1))
    assert ran == []
    orch.reserve_vram.assert_not_called()


def test_a_refused_transient_task_runs_only_when_the_card_has_room(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_GPU_WAIT_POLL_S", 0)

    # Refused, but the card has room: it runs, with no slot to mark or drop.
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 2900 + dispatcher_module._HEADROOM_MB)
    orch = _orch()
    orch.reserve_vram.return_value = ("refused", "card is short")
    assert Dispatcher(orchestrator=orch).run_transient("sing", 2900, lambda: "sung") == "sung"
    orch.mark_loaded.assert_not_called()
    orch.evict.assert_not_called()

    # Refused and short past the wait limit: it never runs.
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 1000)
    orch = _orch()
    orch.reserve_vram.return_value = ("refused", "card is short")
    d = Dispatcher(orchestrator=orch)
    d.gpu_wait_s = 0
    ran = []
    with pytest.raises(GpuBusy, match="card is short"):
        d.run_transient("sing", 2900, lambda: ran.append(1))
    assert ran == []
    orch.mark_loaded.assert_not_called()
    orch.evict.assert_not_called()


def test_without_cuda_the_work_runs_with_no_reservation(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_cuda_available", lambda: False)
    orch = _orch()
    assert Dispatcher(orchestrator=orch).run_transient("sing", 2900, lambda: "sung") == "sung"
    assert orch.method_calls == []


# ---- the catalog ---------------------------------------------------------------------
def test_the_catalog_names_one_file_with_its_address_length_and_sha256():
    assert CATALOG["files"] == ["hdemucs_high_trained.pt"] and CATALOG["verify_published_files"] is True
    detail = CATALOG["file_details"]["hdemucs_high_trained.pt"]
    assert detail["url"] == CATALOG["source"]["base_url"] + "hdemucs_high_trained.pt"
    assert detail["url"].startswith("https://download.pytorch.org/torchaudio/")
    assert detail["bytes"] == 334697255 and re.fullmatch(r"[0-9a-f]{64}", detail["sha256"])
    assert CATALOG["local_dir"] == "data/models/hdemucs-high"
    assert sing_in_voice.reserve_mb() == CATALOG["vram"]["reserve_mb"] and CATALOG["vram"]["exclusive"] is False


def test_consent_withdrawn_while_the_job_waits_for_the_card_stops_it(library, monkeypatch):
    seen: list = []
    monkeypatch.setattr(voice_sing, "sing_in_voice", _stand_in(seen))

    def run_after_withdrawal(name, vram_mb, work, **kw):
        Path(str(library["voice"]) + ".consent").unlink()
        return work()

    monkeypatch.setattr(app_module._dispatcher, "run_transient", run_after_withdrawal)
    job = _finished(_post(library).json()["job_id"])
    assert job["status"] == "error", job
    assert seen == [] and list(library["out"].glob("*.wav")) == []
