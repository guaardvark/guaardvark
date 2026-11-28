"""Key estimation on synthetic signals, and the registration hook that records it."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from flask import Flask

from backend.services import audio_key_estimate as ake

SR = 22050


def _midi_hz(m: int) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def _tone(midi: int, seconds: float, harmonics=(1.0,)) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return sum(a * np.sin(2 * np.pi * _midi_hz(midi) * (i + 1) * t) for i, a in enumerate(harmonics))


def _progression(chords, seconds=2.0, harmonics=(1.0,), repeats=3) -> np.ndarray:
    parts = [sum(_tone(m, seconds, harmonics) for m in chord) / len(chord) for chord in chords] * repeats
    return (np.concatenate(parts) * 0.3).astype(np.float32)


C_MAJOR = [[60, 64, 67], [65, 69, 72], [67, 71, 74], [60, 64, 67]]      # C F G C
A_MINOR = [[57, 60, 64], [62, 65, 69], [64, 68, 71], [57, 60, 64]]      # Am Dm E Am
FS_MAJOR = [[66, 70, 73], [71, 75, 78], [61, 65, 68], [66, 70, 73]]     # F# B C# F#
# D1 F1 A1 D1 G1 F1 E1 D1: fundamentals 37-49 Hz, under the 55 Hz chroma floor.
D_MINOR_SUB_LINE = [[26], [29], [33], [26], [31], [29], [28], [26]]
SYNTH_BASS = (1.0, 0.5, 0.35, 0.25, 0.18, 0.12)


@pytest.mark.parametrize("chords,expected", [
    (C_MAJOR, "C major"), (A_MINOR, "A minor"), (FS_MAJOR, "F# major"),
])
def test_chord_progressions_name_their_key(chords, expected):
    est = ake.estimate_key_from_samples(_progression(chords), SR)
    assert est.key == expected
    assert est.confidence >= ake.MIN_CONFIDENCE
    assert est.method == "chroma"


def test_chords_with_overtones_and_stereo_input():
    mono = _progression(C_MAJOR, harmonics=(1.0, 0.5, 0.33, 0.25))
    est = ake.estimate_key_from_samples(np.stack([mono, mono * 0.8], axis=1), SR)
    assert est.key == "C major"


def test_sub_bass_line_is_keyed_from_its_overtones():
    est = ake.estimate_key_from_samples(_progression(D_MINOR_SUB_LINE, harmonics=SYNTH_BASS, repeats=2), SR)
    assert est.method == "overtone"
    assert est.key == "D minor"


def test_sub_bass_line_under_hiss_still_keys():
    line = _progression(D_MINOR_SUB_LINE, harmonics=SYNTH_BASS, repeats=2)
    hiss = np.random.default_rng(7).standard_normal(line.size).astype(np.float32) * 0.02
    assert ake.estimate_key_from_samples(line + hiss, SR).key == "D minor"


def test_pure_sine_sub_bass_has_nothing_to_key_from():
    est = ake.estimate_key_from_samples(_progression(D_MINOR_SUB_LINE, repeats=2), SR)
    assert est.key is None


def test_silence_has_no_key():
    est = ake.estimate_key_from_samples(np.zeros(SR * 10, np.float32), SR)
    assert (est.key, est.confidence, est.method) == (None, 0.0, "silence")


@pytest.mark.parametrize("seed", range(5))
def test_white_noise_has_no_key(seed):
    noise = np.random.default_rng(seed).standard_normal(SR * 20).astype(np.float32) * 0.1
    est = ake.estimate_key_from_samples(noise, SR)
    assert est.key is None
    assert est.method == "atonal"


def test_pink_noise_has_no_key():
    spectrum = np.fft.rfft(np.random.default_rng(1).standard_normal(SR * 20))
    spectrum[1:] /= np.sqrt(np.arange(1, spectrum.size))
    pink = np.fft.irfft(spectrum)
    est = ake.estimate_key_from_samples((pink / np.abs(pink).max() * 0.3).astype(np.float32), SR)
    assert est.key is None


def test_a_single_note_does_not_name_a_key():
    assert ake.estimate_key_from_samples(_progression([[69]], seconds=10, repeats=1), SR).key is None


def test_chords_under_equal_power_noise_still_key():
    chords = _progression(C_MAJOR)
    noise = np.random.default_rng(3).standard_normal(chords.size).astype(np.float32) * chords.std()
    assert ake.estimate_key_from_samples(chords + noise, SR).key == "C major"


def test_only_the_first_minute_of_a_file_is_read(tmp_path):
    # 60 s of C major, then 60 s of F# major: the second half must not count.
    c = _progression(C_MAJOR, repeats=8)[: SR * 60]
    c = np.pad(c, (0, SR * 60 - c.size))
    fs = _progression(FS_MAJOR, repeats=8)
    path = tmp_path / "song.wav"
    sf.write(path, np.concatenate([c, fs]), SR)
    fields = ake.key_fields(path)
    assert fields["key_estimate"] == "C major"
    assert fields["key_confidence"] >= ake.MIN_CONFIDENCE


def test_unreadable_file_gives_no_fields(tmp_path):
    path = tmp_path / "broken.flac"
    path.write_bytes(b"fLaC not audio")
    assert ake.key_fields(path) == {}
    assert ake.key_fields(tmp_path / "missing.wav") == {}


@pytest.fixture
def c_major_wav(tmp_path):
    path = tmp_path / "c.wav"
    sf.write(path, _progression(C_MAJOR), SR)
    return path


def test_music_and_fx_metadata_gain_key_fields(c_major_wav):
    for meta in ({"backend": "ace_step_1.5_turbo", "style_prompt": "folk", "lyrics": ""},
                 {"backend": "stable_audio_open_1.0", "prompt": "glass bell"},
                 {"source": "music_generation", "caption": "folk"}):
        out = ake.with_key_fields(meta, c_major_wav)
        assert out["key_estimate"] == "C major"
        assert out == {**meta, "key_estimate": "C major", "key_confidence": out["key_confidence"]}


def test_speech_and_other_metadata_are_left_alone(c_major_wav):
    speech = {"backend": "kokoro", "text": "Hello there", "voice": "af_heart"}
    assert ake.with_key_fields(speech, c_major_wav) is speech
    assert ake.with_key_fields(None, c_major_wav) is None
    assert ake.with_key_fields({"model": "x"}, c_major_wav) == {"model": "x"}
    given = {"prompt": "pad", "key_estimate": "D minor", "key_confidence": 0.2}
    assert ake.with_key_fields(given, c_major_wav) is given


def test_a_failing_analysis_leaves_metadata_unchanged(monkeypatch, c_major_wav):
    def boom(_path):
        raise RuntimeError("analysis blew up")
    monkeypatch.setattr(ake, "estimate_key", boom)
    meta = {"prompt": "pad"}
    assert ake.with_key_fields(meta, c_major_wav) == meta


# ---- the /api/outputs/register hook ----------------------------------------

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
    monkeypatch.setattr(outputs_api, "register_file", fake_register_file)
    app = Flask(__name__)
    app.register_blueprint(outputs_api.outputs_bp)
    return app.test_client(), calls


def test_registering_a_music_render_records_its_key(register_client, c_major_wav):
    client, calls = register_client
    resp = client.post("/api/outputs/register", json={
        "physical_path": str(c_major_wav), "folder_name": "Audio",
        "file_metadata": {"backend": "ace_step_v1_3.5b", "style_prompt": "folk"}})
    assert resp.status_code == 201
    meta = calls[0]["file_metadata"]
    assert meta["style_prompt"] == "folk"
    assert meta["key_estimate"] == "C major"
    assert meta["key_confidence"] >= ake.MIN_CONFIDENCE


def test_registering_speech_or_non_audio_is_not_analysed(register_client, c_major_wav):
    client, calls = register_client
    voice = {"backend": "kokoro", "text": "Hi"}
    client.post("/api/outputs/register", json={
        "physical_path": str(c_major_wav), "folder_name": "Audio", "file_metadata": voice})
    client.post("/api/outputs/register", json={
        "physical_path": str(c_major_wav), "folder_name": "Videos", "file_metadata": {"prompt": "x"}})
    assert calls[0]["file_metadata"] == voice
    assert calls[1]["file_metadata"] == {"prompt": "x"}


def test_registration_survives_a_failing_analysis(monkeypatch, register_client, c_major_wav):
    client, calls = register_client

    def boom(_path):
        raise MemoryError("no room")
    monkeypatch.setattr(ake, "estimate_key", boom)
    resp = client.post("/api/outputs/register", json={
        "physical_path": str(c_major_wav), "folder_name": "Audio", "file_metadata": {"prompt": "x"}})
    assert resp.status_code == 201
    assert calls[0]["file_metadata"] == {"prompt": "x"}
