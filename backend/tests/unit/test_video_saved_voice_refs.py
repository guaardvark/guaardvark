"""A saved voice as a reference on the MiniMax H3 reference build: the clip
needs its consent record to be a voice reference, on the Studio route and in
the generate_video tool."""
import pytest

from backend import config
from backend.services.audio_foundry_models import voice_consent


@pytest.fixture
def voice_refs(tmp_path, monkeypatch):
    """An uploads folder with one consented clip and one without consent."""
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path))
    consent = voice_consent()
    folder = consent.references_dir(tmp_path)
    folder.mkdir()
    saved = folder / "my-voice.wav"
    saved.write_bytes(b"RIFF saved")
    consent.write_record(saved, source="test")
    plain = folder / "guide-track.wav"
    plain.write_bytes(b"RIFF plain")
    return {"saved": saved, "plain": plain, "root": tmp_path}


def test_voice_reference_needs_the_clips_consent_record(voice_refs):
    from backend.api.batch_video_generation_api import _voice_reference_refusal
    assert _voice_reference_refusal(str(voice_refs["saved"])) is None
    refusal = _voice_reference_refusal(str(voice_refs["plain"]))
    assert "guide-track.wav" in refusal and "no consent has been recorded" in refusal


def test_audio_outside_the_voice_references_is_not_checked(voice_refs):
    from backend.api.batch_video_generation_api import _voice_reference_refusal
    other = voice_refs["root"] / "song.wav"
    other.write_bytes(b"RIFF song")
    assert _voice_reference_refusal(str(other)) is None


def test_a_recording_changed_after_consent_is_refused(voice_refs):
    from backend.api.batch_video_generation_api import _voice_reference_refusal
    voice_refs["saved"].write_bytes(b"RIFF someone else")
    assert "changed after consent" in _voice_reference_refusal(str(voice_refs["saved"]))


def test_tool_resolves_a_saved_voice_id_to_its_consented_clip(voice_refs):
    from backend.tools.image_tools import _saved_voice_clip
    path, err = _saved_voice_clip("clone:my-voice.wav")
    assert err is None and path == str(voice_refs["saved"].resolve())
    path, err = _saved_voice_clip("clone:guide-track.wav")
    assert path is None and "no consent has been recorded" in err
    path, err = _saved_voice_clip("clone:gone.wav")
    assert path is None and "gone.wav" in err


def test_tool_compiles_a_saved_voice_as_a_voice_reference(monkeypatch):
    from backend.services import media_director
    from backend.tools.image_tools import _default_reference_prompt
    monkeypatch.setattr(media_director, "verbatim_prompts_enabled", lambda: True)
    refs = {"ref_images": ["/p.png"], "ref_videos": [], "ref_audios": ["/rain.wav", "/my-voice.wav"]}
    params = {"duration_frames": 124, "fps": 24}
    compiled = _default_reference_prompt("<Picture 1> greets the room", refs, params, {1})
    assert "<Audio 2> is the voice-timbre reference for" in compiled
    assert "<Audio 1> is the voice-timbre reference" not in compiled
    plain = _default_reference_prompt("<Picture 1> greets the room", refs, params)
    assert "voice-timbre reference" not in plain
