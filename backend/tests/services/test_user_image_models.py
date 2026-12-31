"""User image catalog: entry shapes, family-safe ids, generator registration, LoRA resolution."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import user_image_models as uim
from backend.tests.fixtures.model_files import safetensors_bytes, write_model_file


def _generator(tmp_path):
    return SimpleNamespace(
        models_dir=tmp_path / "stable_diffusion",
        available_models={"zimage-turbo": "Tongyi-MAI/Z-Image-Turbo", "sd-xl": "stabilityai/stable-diffusion-xl-base-1.0"},
        model_meta={},
        hidden_models=set(),
        license_fields=lambda _model_id: {},
        commercial_block_reason=lambda _model_id: None,
    )


@pytest.fixture
def catalog_dir(tmp_path, monkeypatch):
    path = tmp_path / "user_image_models.json"
    monkeypatch.setattr(uim, "_CATALOG_PATH_OVERRIDE", path)
    return path


def test_ids_carry_the_family_and_scrub_other_markers():
    # The page and stills_defaults read the family off the id string, so a slug
    # must not carry another family's marker.
    assert uim.user_model_id("Juggernaut XL v9", "sdxl") == "user-sdxl-juggernaut-xl-v9"
    assert uim.user_model_id("krea xl mix", "sd") == "user-sd-mix"
    assert uim.user_model_id("flux style", "zimage") == "user-zimage-style"
    assert uim.user_model_id("qwen-image-21 remix", "flux") == "user-flux-remix"
    assert uim.user_model_id("flux style", "qwen-image-21") == "user-qwen-image-21-style"
    assert uim.user_model_id("thing", "sd", taken={"user-sd-thing"}) == "user-sd-thing-2"


def test_suggest_role_and_family():
    assert uim.suggest_role_and_family([], "my_lora.safetensors", "x/y", False) == ("lora", "zimage")
    assert uim.suggest_role_and_family([], None, "RunDiffusion/Juggernaut-XL-v9", True) == ("generation", "sdxl")
    assert uim.suggest_role_and_family([{"src": "model.safetensors"}], None, "someone/realism-sd15", False) == ("generation", "sd")


def test_snapshot_entry_registers_as_a_repo(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    mid, entry = uim.add_user_model(
        gen, role="generation", family="sdxl", hf_repo="RunDiffusion/Juggernaut-XL-v9",
        files=[], has_model_index=True, name="Juggernaut XL",
    )
    assert entry["kind"] == "snapshot" and entry["files"] == []
    assert gen.available_models[mid] == "RunDiffusion/Juggernaut-XL-v9"
    assert gen.family_overrides[mid] == "sdxl"
    assert gen.family_overrides["RunDiffusion/Juggernaut-XL-v9"] == "sdxl"
    assert gen.model_meta[mid]["user"] is True and mid not in gen.hidden_models
    saved = json.loads(catalog_dir.read_text())
    assert mid in saved["models"]
    uim.remove_user_model(gen, mid)
    assert mid not in gen.available_models and mid not in json.loads(catalog_dir.read_text())["models"]


def test_single_file_only_for_sd_families(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    with pytest.raises(ValueError, match="diffusers repo"):
        uim.add_user_model(
            gen, role="generation", family="zimage", hf_repo="x/y",
            files=[{"src": "merged.safetensors"}], has_model_index=False,
        )
    mid, entry = uim.add_user_model(
        gen, role="generation", family="sd", hf_repo="x/y",
        files=[{"src": "merged.safetensors", "size": 2_000_000_000}], has_model_index=False, name="merged",
    )
    assert entry["kind"] == "single_file"
    sentinel = uim.user_sentinel(mid)
    assert gen.available_models[mid] == sentinel
    assert gen.user_files[sentinel]["files"] == [
        {"src": "merged.safetensors", "dst": "merged.safetensors", "size": 2_000_000_000},
    ]
    assert uim.user_files_present(gen, sentinel) is False
    target = gen.models_dir / mid / "merged.safetensors"
    write_model_file(target)
    assert uim.user_files_present(gen, sentinel) is True


def test_lora_entry_is_hidden_from_the_picker_and_resolves_to_a_path(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    sdxl_mid, sdxl_entry = uim.add_user_model(
        gen, role="lora", family="sdxl", hf_repo="x/y", files=[{"src": "sdxl_l.safetensors"}], name="XL LoRA",
    )
    assert sdxl_entry["engine"] == "comfy" and sdxl_entry["local_subdir"] == "loras"
    uim.remove_user_model(gen, sdxl_mid)

    mid, entry = uim.add_user_model(gen, role="lora", family="zimage", hf_repo="x/y", files=[{"src": "l.safetensors"}], name="Realism")
    assert entry["applies_to"] == ["zimage"] and mid in gen.hidden_models
    rows = uim.catalog_rows(gen)
    assert rows[0]["id"] == mid and rows[0]["is_downloaded"] is False

    paths, scale, err = uim.resolve_user_loras(gen, "zimage-turbo", [{"id": mid}])
    assert paths == [] and "not installed" in err
    target = gen.models_dir / mid / "l.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(safetensors_bytes(2, name="layers.0.attention.to_q.lora_A.weight"))
    paths, scale, err = uim.resolve_user_loras(gen, "zimage-turbo", [{"id": mid, "strength": 0.6}])
    assert err is None and paths == [str(target)] and scale == 0.6
    paths, scale, err = uim.resolve_user_loras(gen, "sd-xl", [mid])
    assert paths == [] and "does not apply" in err
    paths, scale, err = uim.resolve_user_loras(gen, "zimage-turbo", [{"id": "zimage-turbo"}])
    assert "not a LoRA" in err
    assert uim.resolve_user_loras(gen, "auto", []) == ([], None, None)
    assert uim.user_download_dir(gen, mid) == gen.models_dir / mid


def test_load_user_catalog_skips_bad_rows(catalog_dir, tmp_path):
    catalog_dir.write_text(json.dumps({"models": {
        "user-sd-good": {"name": "g", "role": "generation", "family": "sd", "kind": "snapshot",
                         "hf_repo": "a/b", "files": [], "user": True},
        "sd-xl": {"name": "shipped id must not be overridden"},
    }}))
    gen = _generator(tmp_path)
    assert uim.load_user_catalog(gen) == 1
    assert gen.available_models["user-sd-good"] == "a/b"
    assert gen.available_models["sd-xl"] == "stabilityai/stable-diffusion-xl-base-1.0"


def test_flux_generation_is_one_comfy_unet(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    mid, entry = uim.add_user_model(
        gen, role="generation", family="flux", hf_repo="someone/flux-finetune",
        files=[{"src": "flux1-dev-fp8.safetensors", "size": 12_000_000_000}],
        has_model_index=False, name="Flux FP8",
    )
    assert entry["kind"] == "comfy_files" and entry["engine"] == "comfy"
    assert entry["local_subdir"] == "unet"
    assert entry["size_gb"] == round(12_000_000_000 / (1024 ** 3), 3)
    assert gen.model_meta[mid]["engine"] == "comfy"
    dest = uim.user_download_dir(gen, mid)
    from backend.services.video_model_registry import comfyui_models_dir
    assert dest == comfyui_models_dir() / "unet"
    uim.remove_user_model(gen, mid)


def test_qwen_image_21_generation_is_one_safetensors_in_diffusion_models(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    mid, entry = uim.add_user_model(
        gen, role="generation", family="qwen-image-21", hf_repo="example-org/Qwen-Image-2.1-Finetune-GGUF",
        files=[{"src": "qwen-image-2.1-FT-fp8.safetensors", "size": 7_120_000_000}],
        has_model_index=False, name="Qwen 2.1 UC fp8",
    )
    assert mid.startswith("user-qwen-image-21-")
    assert entry["kind"] == "comfy_files" and entry["engine"] == "comfy"
    assert entry["like"] == "qwen-image-21" and entry["local_subdir"] == "diffusion_models"
    from backend.services.video_model_registry import comfyui_models_dir
    assert uim.user_download_dir(gen, mid) == comfyui_models_dir() / "diffusion_models"
    uim.remove_user_model(gen, mid)


@pytest.mark.parametrize("family,src,fragment", [
    ("qwen-image-21", "qwen-image-2.1-FT-Q8_0.gguf", "loads .safetensors with UNETLoader"),
    ("qwen-image-21", "qwen-image-2.1-FT-MLX-8bit.safetensors", "Apple MLX"),
    ("flux", "flux1-dev-MLX-4bit.safetensors", "Apple MLX"),
])
def test_comfy_weight_files_the_loader_cannot_read_are_refused_at_add(catalog_dir, tmp_path, family, src, fragment):
    gen = _generator(tmp_path)
    with pytest.raises(ValueError, match=fragment):
        uim.add_user_model(
            gen, role="generation", family=family, hf_repo="someone/repack",
            files=[{"src": src}], has_model_index=False,
        )
    assert not catalog_dir.exists()


def test_preview_warns_about_files_the_suggested_family_cannot_load(monkeypatch):
    listed = [
        {"src": "qwen-image-2.1-FT-Q8_0.gguf", "size": 1},
        {"src": "qwen-image-2.1-FT-MLX-8bit.safetensors", "size": 1},
        {"src": "qwen-image-2.1-FT-fp8.safetensors", "size": 1},
    ]
    monkeypatch.setattr(uim, "inspect_hf_repo", lambda url: {
        "hf_repo": "example-org/Qwen-Image-2.1-Finetune-GGUF", "revision": "main", "src": None,
        "files": listed, "gated": False, "truncated": False, "has_model_index": False,
        "pipeline_tag": "text-to-image", "index_class": None, "license": "other",
        "base_model": ["Qwen/Qwen-Image-2.1"], "token_present": False, "warnings": [],
    })
    preview = uim.preview_hf_url("https://huggingface.co/example-org/Qwen-Image-2.1-Finetune-GGUF")
    assert preview["suggested_family"] == "qwen-image-21"
    problems = {f["src"]: f.get("problem") for f in preview["files"]}
    assert problems["qwen-image-2.1-FT-fp8.safetensors"] is None
    assert "loads .safetensors with UNETLoader" in problems["qwen-image-2.1-FT-Q8_0.gguf"]
    assert "Apple MLX" in problems["qwen-image-2.1-FT-MLX-8bit.safetensors"]
    assert any("qwen-image-2.1-FT-Q8_0.gguf" in w and "loads .safetensors with UNETLoader" in w for w in preview["warnings"])
    assert any("MLX-8bit" in w and "Apple MLX" in w for w in preview["warnings"])
    assert preview["base_model"] == ["Qwen/Qwen-Image-2.1"]


def test_path_traversal_src_rejected(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    with pytest.raises(ValueError, match="inside the repo"):
        uim.add_user_model(
            gen, role="lora", family="zimage", hf_repo="x/y",
            files=[{"src": "../evil.safetensors"}],
        )


def test_duplicate_same_files_raises(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    uim.add_user_model(
        gen, role="lora", family="zimage", hf_repo="x/y", files=[{"src": "l.safetensors"}], name="A",
    )
    with pytest.raises(uim.DuplicateUserModel):
        uim.add_user_model(
            gen, role="lora", family="zimage", hf_repo="x/y", files=[{"src": "l.safetensors"}], name="B",
        )


def test_cannot_remove_shipped_key(catalog_dir, tmp_path):
    with pytest.raises(ValueError, match="shipped"):
        uim.remove_user_model(_generator(tmp_path), "sd-xl")


def test_download_user_files_stops_before_hf(catalog_dir, tmp_path, monkeypatch):
    import threading
    gen = _generator(tmp_path)
    mid, _ = uim.add_user_model(
        gen, role="lora", family="zimage", hf_repo="x/y",
        files=[{"src": "l.safetensors"}], name="Stop me",
    )
    sentinel = uim.user_sentinel(mid)
    stop = threading.Event()
    stop.set()
    called = []
    monkeypatch.setattr(
        "huggingface_hub.hf_hub_download",
        lambda **kw: called.append(kw) or str(tmp_path / "nope"),
    )
    ok, err = uim.download_user_files(gen, sentinel, stop=stop)
    assert ok is False and "stalled" in (err or "").lower()
    assert called == []


_LOKR_HEADER = {
    "diffusion_model.blocks.0.attn.gate.alpha": [],
    "diffusion_model.blocks.0.attn.gate.lokr_w1": [4, 4],
    "diffusion_model.blocks.0.attn.gate.lokr_w2": [64, 64],
}
_KREA2_LORA_HEADER = {
    "diffusion_model.blocks.0.attn.wq.lora_A.weight": [16, 3072],
    "diffusion_model.blocks.0.attn.wq.lora_B.weight": [3072, 16],
}


def _inspected(hf_repo, files, *, src=None, base_model=(), trigger_words=()):
    return lambda url: {
        "hf_repo": hf_repo, "revision": "main", "src": src, "files": [dict(f) for f in files],
        "gated": False, "truncated": False, "has_model_index": False, "pipeline_tag": None,
        "index_class": None, "license": None, "base_model": list(base_model),
        "trigger_words": list(trigger_words), "token_present": False, "warnings": [],
    }


def test_preview_files_a_lokr_without_lora_in_its_name_as_an_adapter_and_says_why(monkeypatch):
    # RudySen/Krea2-realism-V2: one LoKr file named for its style alone.
    monkeypatch.setattr(uim, "inspect_hf_repo", _inspected(
        "RudySen/Krea2-realism-V2", [{"src": "Krea2-realism-V2.safetensors", "size": 1}],
        base_model=["krea/Krea-2-Turbo"],
    ))
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *a, **k: _LOKR_HEADER)
    monkeypatch.setattr(uim, "hf_header_trigger_words", lambda *a, **k: [])
    preview = uim.preview_hf_url("https://huggingface.co/RudySen/Krea2-realism-V2")
    assert (preview["suggested_role"], preview["suggested_family"]) == ("lora", "krea2")
    assert preview["matches"][0]["role"] == "lora"
    row = preview["files"][0]
    assert row["arch"] == "lora" and row["arch_label"] == "LoKr adapter"
    assert row["problem"].startswith("Krea2-realism-V2.safetensors can't be added as a Krea 2 LoRA.")
    assert any("LoKr adapter" in w for w in preview["warnings"])


def test_preview_suggests_lora_for_a_repo_of_adapters_with_none_picked(monkeypatch):
    files = [{"src": "ink_style.safetensors", "size": 1}, {"src": "film_style.safetensors", "size": 1}]
    monkeypatch.setattr(uim, "inspect_hf_repo", _inspected(
        "someone/krea2-styles", files, base_model=["krea/Krea-2-Turbo"],
    ))
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *a, **k: _KREA2_LORA_HEADER)
    monkeypatch.setattr(uim, "hf_header_trigger_words", lambda repo, src, revision="main": [src.split("_")[0]])
    preview = uim.preview_hf_url("https://huggingface.co/someone/krea2-styles")
    assert (preview["suggested_role"], preview["suggested_family"]) == ("lora", "krea2")
    assert [f["trigger_words"] for f in preview["files"]] == [["ink"], ["film"]]
    # No file picked yet: only the card's words are the repo's.
    assert preview["trigger_words"] == []
    assert not preview["warnings"]


def test_preview_trigger_words_join_the_card_and_the_picked_files_header(monkeypatch):
    monkeypatch.setattr(uim, "inspect_hf_repo", _inspected(
        "someone/zimage-pixel", [{"src": "pixel.safetensors", "size": 1}],
        base_model=["Tongyi-MAI/Z-Image-Turbo"], trigger_words=["Pixel Art"],
    ))
    monkeypatch.setattr(
        "backend.services.text_encoder_check.hf_tensors",
        lambda *a, **k: {"layers.0.attention.to_q.lora_A.weight": [16, 3840]},
    )
    monkeypatch.setattr(uim, "hf_header_trigger_words", lambda *a, **k: ["pixel art", "PixArFK"])
    preview = uim.preview_hf_url("https://huggingface.co/someone/zimage-pixel")
    assert preview["trigger_words"] == ["Pixel Art", "PixArFK"]


def test_preview_without_headers_has_the_cards_trigger_words(monkeypatch):
    monkeypatch.setattr(uim, "inspect_hf_repo", _inspected(
        "someone/zimage-pixel", [{"src": "pixel_lora.safetensors", "size": 1}], trigger_words=["Pixel Art"],
    ))

    def _no_read(*_a, **_k):
        raise AssertionError("read_headers=False must not read a header")

    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", _no_read)
    monkeypatch.setattr(uim, "hf_header_trigger_words", _no_read)
    preview = uim.preview_hf_url("https://huggingface.co/someone/zimage-pixel", read_headers=False)
    assert preview["trigger_words"] == ["Pixel Art"]


def test_lora_entries_keep_trigger_words_and_rows_show_them(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    mid, entry = uim.add_user_model(
        gen, role="lora", family="zimage", hf_repo="x/y", files=[{"src": "l.safetensors"}],
        name="Pixel", trigger_words=["Pixel Art", "PixArFK", "pixel art", "none"],
    )
    assert entry["trigger_words"] == ["Pixel Art", "PixArFK"]
    assert json.loads(catalog_dir.read_text())["models"][mid]["trigger_words"] == ["Pixel Art", "PixArFK"]
    # An entry saved before trigger words were read still lists.
    older = {k: v for k, v in entry.items() if k != "trigger_words"}
    uim.register_entry(gen, "user-zimage-older", older)
    rows = {r["id"]: r for r in uim.catalog_rows(gen)}
    assert rows[mid]["trigger_words"] == ["Pixel Art", "PixArFK"]
    assert rows["user-zimage-older"]["trigger_words"] == []
    _, model_entry = uim.add_user_model(
        gen, role="generation", family="sdxl", hf_repo="a/b", files=[], has_model_index=True,
        trigger_words=["tok"],
    )
    assert "trigger_words" not in model_entry


def test_adapter_scale_is_read_as_strength(catalog_dir, tmp_path):
    gen = _generator(tmp_path)
    mid, _ = uim.add_user_model(gen, role="lora", family="zimage", hf_repo="x/y", files=[{"src": "l.safetensors"}])
    target = gen.models_dir / mid / "l.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(safetensors_bytes(2, name="layers.0.attention.to_q.lora_A.weight"))
    assert uim.resolve_user_loras(gen, "zimage-turbo", [{"id": mid, "scale": 0.5}])[1] == 0.5
    assert uim.resolve_user_loras(gen, "zimage-turbo", [{"id": mid, "scale": 0.5, "strength": 0.6}])[1] == 0.6
    assert uim.resolve_user_loras(gen, "zimage-turbo", [{"id": mid}])[1] == uim.DEFAULT_LORA_STRENGTH


def test_header_problem_does_not_send_an_unloadable_adapter_to_the_lora_role(monkeypatch):
    # Krea 2 and Z-Image LoRAs load through Diffusers, which cannot read a LoKr:
    # the advice is the one Add would give for it as a LoRA.
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *a, **k: _LOKR_HEADER)
    problem = uim.header_problem(
        role="generation", family="krea2", slot=None, hf_repo="o/r", src="Krea2-realism-V2.safetensors",
    )
    assert problem.startswith("Krea2-realism-V2.safetensors is not a model. It is a LoKr adapter")
    assert "Look for a LoRA version of it." in problem
    assert "Add it as a LoRA" not in problem


def test_header_problem_points_a_loadable_adapter_at_the_lora_role(monkeypatch):
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *a, **k: _KREA2_LORA_HEADER)
    problem = uim.header_problem(
        role="generation", family="krea2", slot=None, hf_repo="o/r", src="ink.safetensors",
    )
    assert problem == "ink.safetensors is a LoRA, not a model. Add it as a LoRA on a model instead."
    # SDXL LoRAs go to ComfyUI, which loads LoKr too.
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *a, **k: _LOKR_HEADER)
    problem = uim.header_problem(
        role="generation", family="sdxl", slot=None, hf_repo="o/r", src="style.safetensors",
    )
    assert problem == "style.safetensors is a LoKr adapter, not a model. Add it as a LoRA on a model instead."


def test_a_lora_for_another_family_names_the_model_it_was_refused_for():
    # On Auto the model is the one Auto resolved to; the refusal names it as the
    # models list does, so "Auto" in the picker is not left unexplained.
    gen = SimpleNamespace(
        user_entries={"user-lora-ink": {"role": "lora", "name": "Ink", "applies_to": ["zimage"]}},
        user_files={},
        model_meta={"moss-image": {"label": "MOSS-Image (ComfyUI)"}},
        license_fields=lambda _model_id: {},
        commercial_block_reason=lambda _model_id: None,
    )
    _, _, err = uim.resolve_user_loras(gen, "moss-image", [{"id": "user-lora-ink"}])
    assert err == "Ink is a Z-Image LoRA and does not apply to MOSS-Image (ComfyUI)."
    assert uim.model_label(gen, "no-such-model", "this model") == "this model"
