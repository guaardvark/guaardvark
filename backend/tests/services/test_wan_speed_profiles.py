"""Wan 2.2 14B Lightning profile: registry entries, LoRA nodes per expert,
the template's 4-step settings, and a plain refusal when the LoRAs are absent."""
import pytest

from backend.services import video_model_registry as vmr
from backend.services.comfyui_video_generator import ComfyUIVideoGenerator, VideoGenerationRequest


def _gen():
    return ComfyUIVideoGenerator.__new__(ComfyUIVideoGenerator)


def test_lightning_loras_are_optional_pairs_per_expert():
    # The T2V high-noise LoRA is also the Lightning LoRA of both S2V singer builds.
    for mid, bases in (("wan22-t2v-lightx2v-high", ["wan22-14b", "wan22-s2v-14b", "wan22-s2v-14b-q4"]),
                       ("wan22-i2v-lightx2v-low", ["wan22-14b-i2v"])):
        entry = vmr.VIDEO_MODEL_REGISTRY[mid]
        assert entry["type"] == "lora" and entry["local_subdir"] == "loras" and entry["size_gb"] == 1.14
        assert entry["applies_to"] == bases
        base = bases[0]
        assert mid not in vmr.VIDEO_MODEL_REGISTRY[base]["requires"]
    assert vmr.verify_registry() == []


def test_wan_floors_now_live_in_the_registry():
    assert vmr.model_capabilities("wan22-14b")["min_steps"] == 20
    assert vmr.model_capabilities("wan22-14b")["default_steps"] == 25
    assert vmr.model_capabilities("wan22-5b")["speed_profiles"] == {}
    prof = vmr.speed_profile_for("wan22-14b-i2v", "lightx2v-4")
    assert prof["steps"] == 4 and prof["cfg"] == 1.0 and prof["shift"] == 5.0 and prof["experimental"] is True
    assert prof["lora_files"] == {
        "unet_high": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors",
        "unet_low": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors",
    }


def test_builder_patches_each_expert_and_takes_the_profile_shift():
    wf = _gen()._create_wan22_t2v_workflow(
        prompt="a river", num_inference_steps=4, guidance_scale=1.0, width=832, height=480,
        lora_high="high.safetensors", lora_low="low.safetensors", shift_override=5.0,
    )
    assert wf["17"] == {"class_type": "LoraLoaderModelOnly",
                        "inputs": {"model": ["1", 0], "lora_name": "high.safetensors", "strength_model": 1.0}}
    assert wf["18"]["inputs"]["model"] == ["2", 0] and wf["18"]["inputs"]["lora_name"] == "low.safetensors"
    assert wf["8"]["inputs"] == {"model": ["17", 0], "shift": 5.0}
    assert wf["9"]["inputs"] == {"model": ["18", 0], "shift": 5.0}
    assert wf["10"]["inputs"]["steps"] == 4 and wf["10"]["inputs"]["cfg"] == 1.0
    assert wf["10"]["inputs"]["end_at_step"] == 2 and wf["11"]["inputs"]["start_at_step"] == 2
    plain = _gen()._create_wan22_t2v_workflow(prompt="a river", width=832, height=480)
    assert "17" not in plain and plain["8"]["inputs"]["model"] == ["1", 0]


def test_i2v_builder_takes_the_same_pair():
    wf = _gen()._create_wan22_i2v_workflow(
        image_filename="s.png", prompt="a river", lora_high="h.safetensors", lora_low="l.safetensors",
        shift_override=5.0, num_inference_steps=4, guidance_scale=1.0,
    )
    assert wf["8"]["inputs"] == {"model": ["17", 0], "shift": 5.0}
    assert wf["9"]["inputs"] == {"model": ["18", 0], "shift": 5.0}


def test_profile_resolution_refuses_missing_loras_and_unknown_names(monkeypatch):
    gen = _gen()
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: False)
    req = VideoGenerationRequest(model="wan22-14b", speed_profile="lightx2v-4")
    prof, err = gen._resolve_wan_profile(req, "wan22-14b")
    assert prof is None and "Manage Video Models" in err and "high noise" in err
    req = VideoGenerationRequest(model="wan22-5b", speed_profile="lightx2v-4")
    prof, err = gen._resolve_wan_profile(req, "wan22-5b")
    assert prof is None and "declares no speed profile" in err
    assert gen._resolve_wan_profile(VideoGenerationRequest(model="wan22-14b"), "wan22-14b") == (None, None)
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    prof, err = gen._resolve_wan_profile(req.__class__(model="wan22-14b", speed_profile="lightx2v-4"), "wan22-14b")
    assert err is None and prof["lora_files"]["unet_high"].endswith("high_noise.safetensors")


def test_profile_loras_are_refused_as_free_adapters():
    assert set(vmr.speed_profile_loras("wan22-14b-i2v")) == {
        "wan22-i2v-lightx2v-high", "wan22-i2v-lightx2v-low",
        "wan22-i2v-lightx2v-1022-high", "wan22-i2v-lightx2v-1022-low"}
    assert vmr.speed_profile_loras("wan22-5b") == {}
    req = VideoGenerationRequest(model="wan22-14b-i2v", adapters=[{"id": "wan22-i2v-lightx2v-high", "strength": 0.7}])
    out, err = _gen()._resolve_adapters(req, "wan22-14b-i2v")
    assert out is None and "speed profile" in err


def test_wan_graph_pins_pytorch_attention_only_when_the_launch_uses_another_backend(monkeypatch):
    assert vmr.VIDEO_MODEL_REGISTRY["wan22-14b-i2v"]["attention"] == "pytorch"
    monkeypatch.setattr(ComfyUIVideoGenerator, "comfy_node_available", lambda self, cls: True)
    monkeypatch.setenv("GUAARDVARK_COMFYUI_ATTENTION", "ck")
    wf = _gen()._create_wan22_i2v_workflow(
        image_filename="s.png", prompt="a river", model_key="wan22-14b-i2v",
        lora_high="h.safetensors", lora_low="l.safetensors", shift_override=5.0, num_inference_steps=4, guidance_scale=1.0,
    )
    assert wf["40"] == {"class_type": "ModelAttentionBackend", "inputs": {"model": ["17", 0], "attention": "pytorch attention"}}
    assert wf["41"]["inputs"]["model"] == ["18", 0]
    assert wf["8"]["inputs"]["model"] == ["40", 0] and wf["9"]["inputs"]["model"] == ["41", 0]
    monkeypatch.setenv("GUAARDVARK_COMFYUI_ATTENTION", "pytorch")
    plain = _gen()._create_wan22_i2v_workflow(image_filename="s.png", prompt="a river", model_key="wan22-14b-i2v")
    assert "ModelAttentionBackend" not in {n["class_type"] for n in plain.values()}


def test_dated_lightning_pairs_resolve_but_are_not_listed():
    for model, profile, dated in (("wan22-14b-i2v", "lightx2v-4-1022", "1022"), ("wan22-14b", "lightx2v-4-1217", "1217")):
        prof = vmr.speed_profile_for(model, profile)
        assert (prof["steps"], prof["cfg"], prof["shift"]) == (4, 1.0, 5.0)
        assert f"high_noise_lora_rank64_lightx2v_4step_{dated}" in prof["lora_files"]["unet_high"]
        assert f"low_noise_lora_rank64_lightx2v_4step_{dated}" in prof["lora_files"]["unet_low"]
        assert list(vmr.model_capabilities(model)["speed_profiles"]) == ["standard", "lightx2v-4"]


@pytest.mark.parametrize("steps,handoff", [(2, 1), (3, 1), (4, 2), (5, 2), (6, 3), (8, 4)])
def test_typed_steps_keep_the_profile_handoff_noise_level(steps, handoff):
    from backend.services import video_render_limits as limits

    profile = vmr.speed_profile_for("wan22-14b-i2v", "lightx2v-4")
    assert limits.expert_handoff_step(steps, profile) == handoff


def test_handoff_is_half_way_without_a_profile_and_leaves_each_expert_a_step():
    from backend.services import video_render_limits as limits

    assert [limits.expert_handoff_step(n) for n in (2, 3, 20, 25)] == [1, 1, 10, 12]


def test_builder_hands_off_at_the_step_it_is_given():
    wf = _gen()._create_wan22_i2v_workflow(
        image_filename="s.png", prompt="a river", num_inference_steps=3, handoff_step=1, guidance_scale=1.0)
    assert wf["10"]["inputs"]["end_at_step"] == 1 and wf["11"]["inputs"]["start_at_step"] == 1


@pytest.mark.parametrize("name,expert", [
    ("style_high_noise.safetensors", "high"), ("Style-HN-v2.safetensors", "high"),
    ("style_low.safetensors", "low"), ("style.LowNoise.safetensors", "low"),
    ("highlands.safetensors", None), ("slow_motion.safetensors", None), ("style.safetensors", None),
    ("high_to_low.safetensors", None),
])
def test_lora_expert_is_read_from_the_file_name(name, expert):
    assert vmr.lora_expert({"dst": name}) == expert
    assert vmr.lora_expert({"dst": "style.safetensors", "expert": "low"}) == "low"


def test_an_expert_lora_goes_on_its_expert_only():
    rows = [{"filename": "h.safetensors", "strength": 1.0, "expert": "high"},
            {"filename": "l.safetensors", "strength": 1.0, "expert": "low"},
            {"filename": "both.safetensors", "strength": 0.7}]
    for build, extra in ((_gen()._create_wan22_i2v_workflow, {"image_filename": "s.png"}),
                         (_gen()._create_wan22_t2v_workflow, {})):
        wf = build(prompt="a river", extra_loras=rows, **extra)

        def chain(ref):
            names = []
            while wf[ref[0]]["class_type"] == "LoraLoaderModelOnly":
                names.append(wf[ref[0]]["inputs"]["lora_name"])
                ref = wf[ref[0]]["inputs"]["model"]
            return ref[0], names

        assert chain(wf["8"]["inputs"]["model"]) == ("1", ["both.safetensors", "h.safetensors"])
        assert chain(wf["9"]["inputs"]["model"]) == ("2", ["both.safetensors", "l.safetensors"])


def test_each_s2v_extend_pass_samples_its_own_lora_chain():
    wf = _gen()._create_wan22_s2v_workflow(
        prompt="sings", negative_prompt="", image_filename="a.png", audio_filename="a.wav", chunks=3,
        lora_file="fast.safetensors", extra_loras=[{"filename": "own.safetensors", "strength": 0.7}])
    samplers = [n for n in wf.values() if n["class_type"] == "KSampler"]
    assert len(samplers) == 3
    sampling = [tuple(n["inputs"]["model"]) for n in samplers]
    assert len(set(sampling)) == 3

    def loras(ref):
        names = []
        while "model" in wf[ref[0]]["inputs"]:
            node = wf[ref[0]]
            if node["class_type"] == "LoraLoaderModelOnly":
                names.append(node["inputs"]["lora_name"])
            ref = node["inputs"]["model"]
        return ref[0], names

    assert {(root, tuple(names)) for root, names in map(loras, sampling)} == {
        ("1", ("own.safetensors", "fast.safetensors"))}
    assert all(wf[ref[0]]["inputs"]["shift"] == 8.0 for ref in sampling)
    # No LoRA, nothing to lose: the passes share one model.
    plain = _gen()._create_wan22_s2v_workflow(
        prompt="sings", negative_prompt="", image_filename="a.png", audio_filename="a.wav", chunks=2)
    assert len({tuple(n["inputs"]["model"]) for n in plain.values() if n["class_type"] == "KSampler"}) == 1
