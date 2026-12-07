"""MiniMax Music 3's length is an upper limit (issue #483).

The node's max_duration lets the model end the song earlier, so Audio Studio
shows the length as "Up to …", defaulting to the limit. The limit is the same
number everywhere: the registry's max_clip_s, the generator's cap and the
catalog row the slider reads.
"""
from backend.api import batch_video_generation_api as bva
from backend.services import audio_foundry_models as afm
from backend.services import comfyui_music_generator as m3
from backend.services import video_model_registry as vmr

MODEL = "minimax-music3-int8"


def _row(monkeypatch):
    monkeypatch.setattr(bva, "_check_model_downloaded", lambda eid: True)
    monkeypatch.setattr(bva, "_missing_check_files", lambda eid: [])
    return afm._minimax_row()


def test_the_catalog_row_names_the_limit_the_generator_and_registry_use(monkeypatch):
    row = _row(monkeypatch)
    assert row["id"] == MODEL
    assert row["max_duration_s"] == vmr.VIDEO_MODEL_REGISTRY[MODEL]["max_clip_s"] == m3.MAX_SECONDS


def test_a_set_limit_is_sent_as_max_duration_and_capped_at_the_limit():
    wf = m3.build_music_workflow(caption="x", seconds=180)
    assert wf["4"]["inputs"]["max_duration"] == 180.0
    over = m3.build_music_workflow(caption="x", seconds=m3.MAX_SECONDS + 60)
    assert over["4"]["inputs"]["max_duration"] == m3.MAX_SECONDS


def test_the_registry_names_the_sample_rate_the_files_have():
    # Three rendered songs were 44,100 Hz stereo (FLAC STREAMINFO).
    text = vmr.VIDEO_MODEL_REGISTRY[MODEL]["description"]
    assert "44.1 kHz stereo" in text
    assert "32 kHz" not in text
