"""Image models list + user-add API, mirroring the video suite."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.tests.fixtures.model_files import write_model_file

try:
    from flask import Flask
    from backend.api import batch_image_generation_api as api
    from backend.api.batch_image_generation_api import batch_image_bp
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


def _generator(tmp_path):
    return SimpleNamespace(
        models_dir=tmp_path / "stable_diffusion",
        available_models={"zimage-turbo": "Tongyi-MAI/Z-Image-Turbo", "sd-xl": "stabilityai/stable-diffusion-xl-base-1.0"},
        model_meta={},
        hidden_models=set(),
        license_fields=lambda _model_id: {},
        commercial_block_reason=lambda _model_id: None,
    )


def _stub_image_inspect(monkeypatch, *, hf_repo, files, has_model_index=False, unwired=None):
    from backend.services import user_image_models as uim

    listed = list(files)

    def fake(_url, **_kwargs):
        return {
            "hf_repo": hf_repo,
            "revision": "main",
            "src": listed[0]["src"] if listed else None,
            "files": listed,
            "has_model_index": has_model_index,
            "gated": False,
            "truncated": False,
            "warnings": [],
            "matches": [],
            "unwired": unwired,
        }

    monkeypatch.setattr(uim, "preview_hf_url", fake)
    _stub_lora_header(monkeypatch, None)


def _stub_lora_header(monkeypatch, problem):
    """The Z-Image LoRA add check reads the file header from the Hub; keep tests offline."""
    from backend.services import zimage_lora_check
    monkeypatch.setattr(zimage_lora_check, "hf_lora_problem", lambda *_a, **_k: problem)


@pytest.fixture(autouse=True)
def _encoder_headers_offline(monkeypatch):
    """The add route reads a picked file's header from the Hub; keep tests offline."""
    monkeypatch.setattr("backend.services.text_encoder_check.hf_header", lambda *_a, **_k: None)
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *_a, **_k: None)


_T5_HEADER = {"shared.weight": [32128, 4096], "encoder.block.0.layer.0.SelfAttention.q.weight": [4096, 4096]}
_CLIP_L_HEADER = {
    "text_model.embeddings.token_embedding.weight": [49408, 768],
    "text_model.encoder.layers.0.self_attn.q_proj.weight": [768, 768],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from backend.services import user_image_models as uim
    monkeypatch.setattr(uim, "_CATALOG_PATH_OVERRIDE", tmp_path / "user_image_models.json")
    app = Flask(__name__)
    app.config.update({"TESTING": True})
    app.register_blueprint(batch_image_bp)
    monkeypatch.setattr(api, "service_available", True, raising=False)
    gen = _generator(tmp_path)
    wrapper = MagicMock()
    wrapper.image_generator = gen
    monkeypatch.setattr(api, "get_batch_image_generator", lambda: wrapper)
    return app.test_client()


def test_from_hf_rejects_non_hf(client):
    payload = client.post("/api/batch-image/models/from-hf", json={"url": "https://civitai.com/x"}).get_json()
    assert payload["success"] is False
    assert "Hugging Face" in ((payload.get("error") or {}).get("message") or "")


def test_from_hf_rejects_dataset(client):
    payload = client.post(
        "/api/batch-image/models/from-hf",
        json={"url": "https://huggingface.co/datasets/org/repo"},
    ).get_json()
    assert payload["success"] is False
    assert "dataset" in ((payload.get("error") or {}).get("message") or "").lower()


def test_user_add_and_delete(client, tmp_path, monkeypatch):
    from backend.services import user_image_models as uim
    _stub_image_inspect(
        monkeypatch,
        hf_repo="someone/zimage-lora",
        files=[{"src": "realism.safetensors", "size": 32_000_000}],
    )
    body = {
        "role": "lora",
        "family": "zimage",
        "hf_repo": "someone/zimage-lora",
        "files": [{"src": "realism.safetensors"}],
        "name": "API lora",
        "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"], payload
    mid = payload["data"]["id"]
    try:
        assert mid.startswith("user-zimage-")
        assert payload["data"]["entry"]["role"] == "lora"
        assert payload["data"]["entry"]["files"][0]["size"] == 32_000_000
        assert payload["data"]["entry"]["size_gb"] == round(32_000_000 / (1024 ** 3), 3)
        forbidden = client.delete("/api/batch-image/models/user/zimage-turbo").get_json()
        assert forbidden["success"] is False
        gone = client.delete(f"/api/batch-image/models/user/{mid}").get_json()
        assert gone["success"] is True
    finally:
        try:
            wrapper = api.get_batch_image_generator()
            uim.remove_user_model(wrapper.image_generator, mid)
        except Exception:
            pass


def test_user_add_ignores_forged_model_index_when_url_inspected(client, monkeypatch):
    from backend.services import user_image_models as uim

    def fake_preview(_url, **_kwargs):
        return {
            "hf_repo": "x/y",
            "revision": "main",
            "src": None,
            "files": [{"src": "merged.safetensors", "size": 100}],
            "has_model_index": False,
            "gated": False,
            "truncated": False,
            "warnings": [],
            "matches": [],
            "unwired": None,
        }

    monkeypatch.setattr(uim, "preview_hf_url", fake_preview)
    monkeypatch.setattr(api, "preview_hf_image_model", api.preview_hf_image_model)
    body = {
        "url": "https://huggingface.co/x/y",
        "role": "generation",
        "family": "zimage",
        "has_model_index": True,
        "files": [{"src": "merged.safetensors"}],
        "name": "Forged",
        "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    assert "diffusers" in ((payload.get("error") or {}).get("message") or "").lower()


def test_user_add_install_409_still_succeeds(client, monkeypatch):
    from backend.utils.response_utils import error_response
    from backend.services import user_image_models as uim
    _stub_image_inspect(
        monkeypatch,
        hf_repo="someone/zimage-lora",
        files=[{"src": "busy.safetensors", "size": 1000}],
    )
    monkeypatch.setattr(
        api, "_start_image_model_download",
        lambda _mid: error_response("Already downloading model: other", 409),
    )
    body = {
        "role": "lora",
        "family": "zimage",
        "hf_repo": "someone/zimage-lora",
        "files": [{"src": "busy.safetensors"}],
        "name": "While busy",
        "install": True,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"], payload
    mid = payload["data"]["id"]
    try:
        assert payload["data"]["download"]["status"] == 409
    finally:
        try:
            wrapper = api.get_batch_image_generator()
            uim.remove_user_model(wrapper.image_generator, mid)
        except Exception:
            pass


def test_user_add_refuses_zimage_lora_the_engine_cannot_load(client, monkeypatch, tmp_path):
    _stub_image_inspect(
        monkeypatch,
        hf_repo="someone/zimage-lokr",
        files=[{"src": "style.safetensors", "size": 4_000_000}],
    )
    _stub_lora_header(monkeypatch, "It is a LoKr adapter.")
    body = {
        "role": "lora",
        "family": "zimage",
        "hf_repo": "someone/zimage-lokr",
        "files": [{"src": "style.safetensors"}],
        "install": True,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    message = (payload.get("error") or {}).get("message") or ""
    assert message == "style.safetensors can't be added as a Z-Image LoRA. It is a LoKr adapter."
    assert not (tmp_path / "user_image_models.json").exists()


def test_user_add_without_url_refuses_unwired(client, monkeypatch):
    _stub_image_inspect(
        monkeypatch,
        hf_repo="Qwen/Qwen-Image",
        files=[{"src": "model.safetensors", "size": 100}],
        unwired={"family": "qwen-image", "reason": "Qwen-Image is not wired yet."},
    )
    body = {
        "role": "generation",
        "family": "zimage",
        "hf_repo": "Qwen/Qwen-Image",
        "files": [{"src": "model.safetensors"}],
        "name": "Qwen",
        "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    assert "not wired" in ((payload.get("error") or {}).get("message") or "").lower()


def test_user_add_without_url_refuses_forged_snapshot(client, monkeypatch):
    _stub_image_inspect(
        monkeypatch,
        hf_repo="x/y",
        files=[{"src": "merged.safetensors", "size": 100}],
        has_model_index=False,
    )
    body = {
        "role": "generation",
        "family": "zimage",
        "hf_repo": "x/y",
        "has_model_index": True,
        "files": [{"src": "merged.safetensors"}],
        "name": "Forged no url",
        "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    assert "diffusers" in ((payload.get("error") or {}).get("message") or "").lower()


def test_list_includes_undownloaded_user_flux(client, monkeypatch):
    from backend.services import user_image_models as uim

    gen = api.get_batch_image_generator().image_generator
    gen.get_available_models = lambda probe_remote=True: {
        "user-flux-fp8": {
            "id": "user:user-flux-fp8",
            "downloaded": False,
            "availability": "downloadable",
            "selectable": True,
            "label": "Flux FP8",
            "description": "",
            "recommended": False,
            "user": True,
            "family": "flux",
            "kind": "comfy_files",
            "order": 1,
            "size_gb": 11.2,
        }
    }
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])
    payload = client.get("/api/batch-image/models").get_json()
    assert payload["success"], payload
    ids = [m["id"] for m in payload["data"]["models"]]
    assert "user-flux-fp8" in ids
    assert "user-flux-fp8" not in [m["id"] for m in payload["data"]["unavailable_models"]]


def test_list_carries_missing_files_for_comfy_rows(client, monkeypatch):
    # A ComfyUI model that lacks its companions says which files Install still
    # fetches, in the editing packs' "<entry>:<file>" shape; offline rows say [].
    from backend.services import user_image_models as uim

    gen = api.get_batch_image_generator().image_generator
    base = {"downloaded": False, "availability": "downloadable", "selectable": True,
            "description": "", "recommended": False, "kind": "comfy_files", "order": 1}
    gen.get_available_models = lambda probe_remote=True: {
        "qwen-image-21": {**base, "id": "comfy:qwen-image-21", "label": "Qwen-Image 2.1", "family": "qwen-image-21",
                          "user": False, "missing_files": ["qwen-image-21-clip:qwen3vl_8b_int8_convrot.safetensors"]},
        "user-qwen-image-21-ft": {**base, "id": "user:user-qwen-image-21-ft", "label": "FT", "family": "qwen-image-21",
                                  "user": True, "missing_files": ["user-qwen-image-21-ft:qwen-image-2.1-FT-fp8.safetensors",
                                                                  "qwen-image-21-vae:qwen_image_2.1_vae_bf16.safetensors"]},
        "zimage-turbo": {**base, "id": "Tongyi-MAI/Z-Image-Turbo", "label": "Z", "family": "zimage", "user": False},
    }
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])
    payload = client.get("/api/batch-image/models").get_json()
    assert payload["success"], payload
    rows = {m["id"]: m for m in payload["data"]["models"]}
    assert rows["qwen-image-21"]["missing_files"] == ["qwen-image-21-clip:qwen3vl_8b_int8_convrot.safetensors"]
    assert rows["user-qwen-image-21-ft"]["missing_files"][0].startswith("user-qwen-image-21-ft:")
    assert rows["zimage-turbo"]["missing_files"] == []
    assert rows["qwen-image-21"]["prompt_style"] == "natural"


def test_generator_missing_files_reads_the_registry_plan(monkeypatch, tmp_path):
    from backend.services import video_model_registry as vmr
    from backend.services.offline_image_generator import OfflineImageGenerator as G

    monkeypatch.setattr(vmr, "comfyui_models_dir", lambda: tmp_path / "models")
    gen = G.__new__(G)
    gen.available_models = {"qwen-image-21": "comfy:qwen-image-21", "flux-dev": "comfy:flux-dev",
                            "zimage-turbo": "Tongyi-MAI/Z-Image-Turbo"}
    gen.comfy_only_models = {"flux-dev", "qwen-image-21", "comfyui"}
    gen.user_entries, gen.user_files, gen.family_overrides = {}, {}, {}
    assert gen.missing_files_for("qwen-image-21") == [
        "qwen-image-21:qwen_image_2.1_int8_convrot.safetensors",
        "qwen-image-21-clip:qwen3vl_8b_int8_convrot.safetensors",
        "qwen-image-21-vae:qwen_image_2.1_vae_bf16.safetensors",
    ]
    assert gen.missing_files_for("zimage-turbo") == []
    assert gen._is_model_downloaded("comfy:qwen-image-21") is False
    for eid in vmr.install_plan("qwen-image-21"):
        entry = vmr.VIDEO_MODEL_REGISTRY[eid]
        p = vmr.resolve_entry_dir(entry) / entry["check_files"][0]
        write_model_file(p)
    assert gen._is_model_downloaded("comfy:qwen-image-21") is True
    assert gen.missing_files_for("qwen-image-21") == []


def test_list_reports_prompt_style_per_model_and_for_auto(client, monkeypatch):
    # The page hides the content-type and anatomy controls for models that
    # read prompts as prose; the list says which ones those are.
    from backend.services import user_image_models as uim

    gen = api.get_batch_image_generator().image_generator
    base = {
        "downloaded": True, "availability": "installed", "selectable": True,
        "description": "", "recommended": False, "user": False, "kind": "diffusers",
    }
    gen.get_available_models = lambda probe_remote=True: {
        "zimage-turbo": {**base, "id": "Tongyi-MAI/Z-Image-Turbo", "label": "Z-Image", "family": "zimage", "order": 1},
        "sd-xl": {**base, "id": "stabilityai/sdxl", "label": "SDXL", "family": "sdxl", "order": 2},
        "user-krea-thing": {**base, "id": "user:krea", "label": "Krea", "family": None, "order": 3},
    }
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])
    payload = client.get("/api/batch-image/models").get_json()
    assert payload["success"], payload
    styles = {m["id"]: m["prompt_style"] for m in payload["data"]["models"]}
    assert styles["zimage-turbo"] == "natural"
    assert styles["sd-xl"] == "tags"
    # No family on the row: the id decides (Krea 2 is a tags family until A/B'd).
    assert styles["user-krea-thing"] == "tags"
    assert payload["data"]["auto_prompt_style"] in ("natural", "tags")


def test_list_auto_prompt_style_follows_what_auto_renders_with(client, monkeypatch):
    # Not the Settings model's family: the model the router would pick for a
    # neutral prompt on this box (Krea 2 on a roomy card, SDXL when Z-Image is
    # not installed), or the Settings default when the generator can honour it.
    from backend.services import user_image_models as uim

    gen = api.get_batch_image_generator().image_generator
    gen.get_available_models = lambda probe_remote=True: {}
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])

    gen._auto_select_model = lambda prompt="", style="realistic": "sd-xl"
    data = client.get("/api/batch-image/models").get_json()["data"]
    assert (data["auto_model"], data["auto_prompt_style"]) == ("sd-xl", "tags")

    gen.configured_default_for_auto = lambda: "zimage-turbo"
    data = client.get("/api/batch-image/models").get_json()["data"]
    assert (data["auto_model"], data["auto_prompt_style"]) == ("zimage-turbo", "natural")

    # Nothing on disk: the router answers None and the family default stands in.
    gen.configured_default_for_auto = lambda: None
    gen._auto_select_model = lambda prompt="", style="realistic": None
    data = client.get("/api/batch-image/models").get_json()["data"]
    assert data["auto_model"] is None
    assert data["auto_prompt_style"] in ("natural", "tags")


def _ram_rows(monkeypatch, *, total_ram, wsl=False):
    """The list on a machine with ``total_ram`` GB, with the registry's RAM needs
    (Z-Image 21, Krea 2 24, FLUX 16, SDXL 10, Realistic Vision 6)."""
    from backend.services import system_load_gate as slg
    from backend.services import user_image_models as uim
    from backend.services.offline_image_generator import OfflineImageGenerator

    monkeypatch.setattr(slg, "total_ram_gb", lambda: total_ram)
    monkeypatch.setattr(slg, "available_ram_gb", lambda: None)
    monkeypatch.setattr(slg, "running_under_wsl", lambda: wsl)
    monkeypatch.delenv("GUAARDVARK_RAM_HARD_MIN_GB", raising=False)
    gen = api.get_batch_image_generator().image_generator
    base = {"downloaded": False, "availability": "downloadable", "selectable": True,
            "description": "", "user": False, "kind": "diffusers"}
    gen.get_available_models = lambda probe_remote=True: {
        "zimage-turbo": {**base, "id": "Tongyi-MAI/Z-Image-Turbo", "label": "Z", "family": "zimage",
                         "recommended": True, "order": 0, "engine": "offline"},
        "flux-dev": {**base, "id": "comfy:flux-dev", "label": "FLUX", "family": "flux",
                     "recommended": False, "order": 1, "engine": "comfy"},
        "krea2-turbo": {**base, "id": "krea/Krea-2-Turbo", "label": "K", "family": "krea2",
                        "recommended": False, "order": 2, "engine": "offline"},
        "sd-xl": {**base, "id": "stabilityai/sdxl", "label": "SDXL", "family": "sdxl",
                  "recommended": False, "order": 4, "engine": "offline"},
        "realistic-vision": {**base, "id": "SG161222/rv", "label": "RV", "family": "sd",
                             "recommended": False, "order": 6, "engine": "offline"},
    }
    needs = {"zimage-turbo": 21.0, "flux-dev": 16.0, "krea2-turbo": 24.0, "sd-xl": 10.0,
             "realistic-vision": 6.0}
    gen.model_ram_need_gb = needs.get
    gen.model_vram_need_mb = lambda key: {"zimage-turbo": 11000, "sd-xl": 8000}.get(key)
    gen.model_needs_missing_card = lambda key: False
    gen._model_family = lambda model: "zimage" if "Z-Image" in str(model) else "other"
    gen.model_fits_ram = lambda key, total: OfflineImageGenerator.model_fits_ram(gen, key, total)
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])
    return gen


def test_list_sends_each_models_ram_and_vram_need_and_the_machine(client, monkeypatch):
    from backend.services import system_load_gate as slg
    _ram_rows(monkeypatch, total_ram=15.0, wsl=True)
    data = client.get("/api/batch-image/models").get_json()["data"]
    rows = {m["id"]: m for m in data["models"]}
    assert rows["zimage-turbo"]["ram_gb"] == 21.0
    assert rows["zimage-turbo"]["vram_mb"] == 11000
    assert rows["realistic-vision"]["vram_mb"] is None
    assert rows["zimage-turbo"]["fits_ram"] is False
    assert rows["flux-dev"]["fits_ram"] is False        # 16 + 1.5 > 15
    assert rows["sd-xl"]["fits_ram"] is True
    assert data["machine"] == {"total_ram_gb": 15.0, "ram_floor_gb": 1.5, "app_ram_gb": slg.APP_RAM_GB, "wsl": True,
                               "app_memory_gb": None}
    assert rows["sd-xl"]["wsl_memory_gb"] is None
    assert rows["zimage-turbo"]["wsl_memory_gb"] == slg.wsl_memory_for_gb(21.0)


def test_the_suggestion_moves_to_the_best_model_that_fits(client, monkeypatch):
    _ram_rows(monkeypatch, total_ram=15.0)
    rows = client.get("/api/batch-image/models").get_json()["data"]["models"]
    # Z-Image and Krea 2 cannot be held; FLUX would fit nothing either and needs
    # ComfyUI; SDXL is the first offline model by catalog order that fits.
    assert [m["id"] for m in rows if m["recommended"]] == ["sd-xl"]


def test_the_suggestion_is_unchanged_where_the_ram_is_there(client, monkeypatch):
    _ram_rows(monkeypatch, total_ram=64.0)
    rows = client.get("/api/batch-image/models").get_json()["data"]["models"]
    assert [m["id"] for m in rows if m["recommended"]] == ["zimage-turbo"]
    assert all(m["fits_ram"] for m in rows)


@pytest.mark.parametrize("total_ram", [6.0, 7.75])
def test_when_nothing_fits_the_suggestion_is_the_model_that_needs_the_least(client, monkeypatch, total_ram):
    # 7.75 GB is what Ubuntu sees on a 16 GB PC. The row stays marked as not fitting,
    # and names the memory= that changes it.
    _ram_rows(monkeypatch, total_ram=total_ram, wsl=True)
    rows = client.get("/api/batch-image/models").get_json()["data"]["models"]
    (row,) = [m for m in rows if m["recommended"]]
    assert row["id"] == "realistic-vision"
    assert row["fits_ram"] is False and row["wsl_memory_gb"] == 11


def test_without_a_graphics_card_the_suggestion_is_one_the_processor_runs(client, monkeypatch):
    gen = _ram_rows(monkeypatch, total_ram=64.0)
    gen.model_needs_missing_card = lambda key: key in ("zimage-turbo", "krea2-turbo")
    rows = {m["id"]: m for m in client.get("/api/batch-image/models").get_json()["data"]["models"]}
    assert rows["zimage-turbo"]["needs_missing_card"] is True
    assert [k for k, m in rows.items() if m["recommended"]] == ["sd-xl"]


@pytest.mark.parametrize("availability, says", [
    ("comfyui_down", "ComfyUI is not running"),
    ("no_engine", "ComfyUI is running but has no image engine"),
])
def test_the_comfyui_router_row_says_which_of_its_two_reasons(client, monkeypatch, availability, says):
    from backend.services import user_image_models as uim

    gen = api.get_batch_image_generator().image_generator
    gen.get_available_models = lambda probe_remote=True: {
        "comfyui": {"id": "comfy:comfyui", "downloaded": False, "availability": availability,
                    "selectable": False, "label": "ComfyUI (auto backend)", "description": "",
                    "recommended": False, "user": False, "family": None, "order": 1, "engine": "comfy"},
    }
    monkeypatch.setattr(uim, "catalog_rows", lambda _g: [])
    monkeypatch.setattr(uim, "family_choices", lambda: [])
    data = client.get("/api/batch-image/models").get_json()["data"]
    (row,) = data["unavailable_models"]
    assert row["reason"].startswith(says)
    assert "could not be reached" not in row["reason"]


def test_dir_bytes_counts_dest_including_incomplete(tmp_path):
    dest = tmp_path / "unet"
    dest.mkdir()
    (dest / "file.safetensors").write_bytes(b"x" * 100)
    (dest / "file.safetensors.incomplete").write_bytes(b"y" * 50)
    hub = tmp_path / "hub"
    hub.mkdir()
    (hub / "huge.incomplete").write_bytes(b"z" * 1_000_000)
    assert api._dir_bytes(dest) == 150
    assert api._dir_bytes(hub) == 1_000_000


def test_dir_bytes_counts_a_hub_cache_file_once(tmp_path):
    blobs, snap = tmp_path / "blobs", tmp_path / "snapshots" / "abc" / "unet"
    blobs.mkdir()
    snap.mkdir(parents=True)
    (blobs / "4e08").write_bytes(b"x" * 4000)
    (snap / "model.safetensors").symlink_to(blobs / "4e08")
    assert api._dir_bytes(tmp_path) == 4000


@pytest.mark.parametrize("fetched_first, ends", [(True, "completed"), (False, "failed")])
def test_a_finished_download_may_take_long_to_load(client, monkeypatch, tmp_path, fetched_first, ends):
    """Only a transfer without new bytes is stalled, not the load that follows it."""
    img = api.get_batch_image_generator().image_generator
    monkeypatch.setattr(api, "_DOWNLOAD_STALL_SECONDS", 0.5)
    monkeypatch.setattr(api, "model_download_status", api._idle_image_download_status())
    monkeypatch.setattr(api, "_persist_image_download_status", lambda: None)
    monkeypatch.setattr(api, "_image_download_watch_dirs", lambda *_a: [tmp_path])
    monkeypatch.setattr(api, "_snapshot_bytes_to_fetch", lambda *_a: 0)
    monkeypatch.setattr(api, "_resolve_catalog_model", lambda _ref: ("realistic-vision", "SG161222/rv"))
    monkeypatch.setattr(img, "commercial_block_reason", lambda _key: None, raising=False)
    monkeypatch.setattr(img, "_is_model_downloaded", lambda _key: False, raising=False)
    monkeypatch.setattr(api.na, "require", lambda *_a: None)

    def install(_model, stop=None, fetched=None):
        if fetched_first:
            fetched.set()
        time.sleep(3)
        return (True, None) if fetched_first else (False, "gave up")

    monkeypatch.setattr(img, "_download_model", install, raising=False)
    assert client.post("/api/batch-image/models/download", json={"model_path": "realistic-vision"}).status_code == 200
    deadline = time.time() + 10
    while api.model_download_status["is_downloading"] and time.time() < deadline:
        time.sleep(0.1)
    assert api.model_download_status["status"] == ends
    assert bool(api.model_download_status["error"]) is (ends == "failed")


def test_bytes_fetched_counts_an_sd_transfer_once(tmp_path):
    # from_pretrained fills the hub cache, save_pretrained then writes the same
    # weights into the install folder: one transfer, two copies on disk.
    dest = tmp_path / "Realistic_Vision_V5.1_noVAE"
    hub = tmp_path / "hub" / "models--SG161222--Realistic_Vision_V5.1_noVAE"
    hub.mkdir(parents=True)
    (hub / "unet.safetensors").write_bytes(b"x" * 4000)
    assert api._bytes_fetched([dest], 0, hub, 0) == 4000

    dest.mkdir()
    (dest / "unet.safetensors").write_bytes(b"x" * 2000)  # fp32 saved as fp16
    assert api._bytes_fetched([dest], 0, hub, 0) == 4000

    (hub / "unet.safetensors").unlink()  # the install removes the cache copy
    assert api._bytes_fetched([dest], 0, hub, 0) == 2000


def test_bytes_fetched_without_a_hub_cache_sums_the_install_folders(tmp_path):
    unet, vae = tmp_path / "unet", tmp_path / "vae"
    unet.mkdir()
    vae.mkdir()
    (unet / "model.safetensors").write_bytes(b"x" * 300)
    (vae / "ae.safetensors").write_bytes(b"y" * 50)
    assert api._bytes_fetched([unet, vae], 100, None, 0) == 250


def test_download_409_while_thread_still_marked_running(client, monkeypatch):
    monkeypatch.setattr(
        api, "_resolve_catalog_model",
        lambda _ref: ("zimage-turbo", "Tongyi-MAI/Z-Image-Turbo"),
    )
    gen = api.get_batch_image_generator().image_generator
    gen._is_model_downloaded = lambda _m: False
    with api.model_download_lock:
        api.model_download_status.update({
            "is_downloading": True,
            "current_model": "other/repo",
            "status": "failed",
            "updated_at": time.time() - 10_000,
            "epoch": 1,
        })
    try:
        payload = client.post(
            "/api/batch-image/models/download",
            json={"model_path": "zimage-turbo"},
        ).get_json()
        assert payload["success"] is False
        assert "Already downloading" in ((payload.get("error") or {}).get("message") or "")
    finally:
        with api.model_download_lock:
            api.model_download_status["is_downloading"] = False


def test_user_add_refuses_a_text_encoder_as_a_flux_model(client, monkeypatch):
    _stub_image_inspect(monkeypatch, hf_repo="comfyanonymous/flux_text_encoders",
                        files=[{"src": "t5xxl_fp16.safetensors", "size": 9}])
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *_a, **_k: _T5_HEADER)
    body = {
        "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/blob/main/t5xxl_fp16.safetensors",
        "role": "generation", "family": "flux", "files": [{"src": "t5xxl_fp16.safetensors"}], "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    assert "is a T5-XXL text encoder, not a FLUX.1 model" in payload["error"]["message"]


def test_user_add_refuses_an_encoder_in_the_wrong_slot(client, monkeypatch):
    _stub_image_inspect(monkeypatch, hf_repo="someone/better-clip", files=[{"src": "clip.safetensors", "size": 9}])
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *_a, **_k: _CLIP_L_HEADER)
    body = {
        "url": "https://huggingface.co/someone/better-clip/blob/main/clip.safetensors",
        "role": "encoder", "family": "flux", "slot": "t5", "files": [{"src": "clip.safetensors"}], "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"] is False
    assert "the T5-XXL slot reads a T5-XXL" in payload["error"]["message"]


def test_user_add_encoder_is_listed_with_its_slot(client, monkeypatch):
    from backend.services import user_image_models as uim
    _stub_image_inspect(monkeypatch, hf_repo="someone/flan-t5", files=[{"src": "flan.safetensors", "size": 9}])
    monkeypatch.setattr("backend.services.text_encoder_check.hf_tensors", lambda *_a, **_k: _T5_HEADER)
    body = {
        "url": "https://huggingface.co/someone/flan-t5/blob/main/flan.safetensors",
        "role": "encoder", "family": "flux", "slot": "t5", "files": [{"src": "flan.safetensors"}],
        "name": "Flan T5", "install": False,
    }
    payload = client.post("/api/batch-image/models/user", json=body).get_json()
    assert payload["success"], payload
    mid = payload["data"]["id"]
    try:
        assert payload["data"]["entry"]["slot"] == "t5"
        assert payload["data"]["entry"]["files"][0]["dst"] == f"user/{mid}/flan.safetensors"
        rows = uim.encoder_rows(api.get_batch_image_generator().image_generator)
        assert [(r["id"], r["slot_label"], r["is_downloaded"]) for r in rows] == [(mid, "T5-XXL", False)]
    finally:
        uim.remove_user_model(api.get_batch_image_generator().image_generator, mid)


def test_comfy_model_install_reports_progress_under_its_row(client, monkeypatch):
    # Qwen-Image 2.1 installs through the video downloader, which names each
    # companion in turn; the modal must still see the run as its own row.
    from backend.api import batch_video_generation_api as video_api

    gen = api.get_batch_image_generator().image_generator
    gen.commercial_block_reason = lambda _key: None
    gen._is_model_downloaded = lambda _key: False
    monkeypatch.setattr(api, "_resolve_catalog_model", lambda _ref: ("qwen-image-21", "comfy:qwen-image-21"))
    monkeypatch.setattr(api, "model_download_status", api._idle_image_download_status())
    monkeypatch.setattr(api, "_DELEGATED_MODEL", None)
    monkeypatch.setattr(video_api, "start_video_model_download", lambda _key: ({"success": True}, 200))

    assert client.post("/api/batch-image/models/download", json={"model_path": "comfy:qwen-image-21"}).status_code == 200
    monkeypatch.setattr(video_api, "_video_model_download_status", {
        "is_downloading": True,
        "current_model": "qwen-image-21-clip",
        "progress": 59,
        "status": "downloading",
        "updated_at": time.time(),
    })
    data = client.get("/api/batch-image/models/download-status").get_json()["data"]
    assert data["current_model"] == "qwen-image-21"
    assert data["progress"] == 59
    assert data["delegated_to"] == "video"


def test_status_of_a_pack_handed_to_the_video_downloader_says_so(client, monkeypatch):
    # The frontend reads both routes; the flag lets it count the run once.
    from backend.api import batch_video_generation_api as video_api

    monkeypatch.setattr(api, "model_download_status", api._idle_image_download_status())
    monkeypatch.setattr(api, "_DELEGATED_MODEL", "qwen-edit")
    monkeypatch.setattr(video_api, "_video_model_download_status", {
        "is_downloading": True,
        "current_model": "qwen-edit-vae",
        "progress": 20,
        "status": "downloading",
        "updated_at": time.time(),
    })
    data = client.get("/api/batch-image/models/download-status").get_json()["data"]
    assert data["current_model"] == "qwen-edit"
    assert data["delegated_to"] == "video"

    # The image downloader's own run carries no flag.
    monkeypatch.setattr(api, "_DELEGATED_MODEL", None)
    monkeypatch.setattr(video_api, "_video_model_download_status", {"is_downloading": False, "status": "idle", "updated_at": 0})
    data = client.get("/api/batch-image/models/download-status").get_json()["data"]
    assert "delegated_to" not in data

