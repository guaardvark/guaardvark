"""Audio engines by role: the table, the Stable Audio 3 ComfyUI entry and graph,
and how a request is matched to an engine."""
import pytest

from backend.services import audio_engines as ae
from backend.services import comfyui_audio_runner as runner
from backend.services import comfyui_audio_workflows as graphs
from backend.services import video_model_registry as vmr

SA3 = "stable-audio-3-medium-comfyui"


def test_every_engine_names_known_roles_and_a_runner():
    for engine_id, spec in ae.AUDIO_ENGINES.items():
        assert set(spec["roles"]) <= set(ae.ROLES), engine_id
        assert spec["runner"] in ae._RUNNERS, engine_id
        if spec["runner"] == "comfyui":
            assert vmr.VIDEO_MODEL_REGISTRY[engine_id]["type"] == "audio"
        else:
            assert spec["route"] in ("fx", "music") and ae._catalog_entry(spec)
    for role, order in ae.ROLE_ORDER.items():
        assert all(role in ae.AUDIO_ENGINES[e]["roles"] for e in order)


def test_sa3_registry_entry_and_graph():
    entry = vmr.VIDEO_MODEL_REGISTRY[SA3]
    assert entry["audio_graph"] == "stable_audio_3" and entry["requires"] == ["stable-audio-3-t5gemma"]
    files = vmr.music_comfyui_map()[SA3]
    assert files["unet"] == "stable_audio_3_medium.safetensors" and files["clip"] == "t5gemma_b_b_ul2.safetensors"
    assert vmr.verify_registry() == []
    wf = graphs.build_audio_workflow("stable_audio_3", files, {
        "model_id": SA3, "prompt": "door slam", "seconds": 2.0, "seed": 5, "steps": 8, "filename_prefix": "audio/x"})
    assert wf["1"]["inputs"] == {"ckpt_name": "stable_audio_3_medium.safetensors"}
    assert wf["2"]["inputs"]["type"] == "stable_audio"
    assert wf["5"]["inputs"]["seconds"] == 2.0
    assert (wf["6"]["inputs"]["steps"], wf["6"]["inputs"]["sampler_name"], wf["6"]["inputs"]["scheduler"]) == (8, "lcm", "simple")
    assert wf["7"]["inputs"]["vae"] == ["1", 2] and wf["8"]["class_type"] == "SaveAudio"


def test_graph_refuses_an_unknown_name_and_a_short_loader_map():
    assert graphs.graph_loaders(None) == ("unet", "clip", "vae")
    with pytest.raises(ValueError):
        graphs.build_audio_workflow("no_such_graph", {}, {"model_id": "x"})
    with pytest.raises(ValueError):
        graphs.build_audio_workflow("stable_audio_3", {"unet": "a.safetensors"}, {"model_id": SA3})


def test_steps_are_floored_and_an_overlong_piece_is_refused():
    assert runner.clamp_request(SA3, seconds=3, steps=2) == {"seconds": 3.0, "steps": 8}
    with pytest.raises(ValueError):
        runner.clamp_request(SA3, seconds=241, steps=None)


def test_role_picks_the_first_installed_engine(monkeypatch):
    monkeypatch.setattr(ae, "installed", lambda e: e == "stable-audio-open")
    assert ae.chosen_engine("spot_fx") == "stable-audio-open"
    assert ae.resolve("spot_fx", None, 2.0) == "stable-audio-open"
    with pytest.raises(ae.EngineError) as named:
        ae.resolve("spot_fx", SA3, 2.0)
    assert named.value.extra == {"needs_install": SA3}
    with pytest.raises(ae.EngineError):
        ae.resolve("spot_fx", "ace-step-1.5", 2.0)
    with pytest.raises(ae.EngineError):
        ae.resolve("spot_fx", None, 48.0)
    with pytest.raises(ae.EngineError) as none_yet:
        ae.resolve("foley_bed", None, 2.0)
    assert none_yet.value.status == 501
