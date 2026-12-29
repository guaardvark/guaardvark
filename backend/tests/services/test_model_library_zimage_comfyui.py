"""The Z-Image row counts and removes the ComfyUI files Z-Image renders with.

With GUAARDVARK_ZIMAGE_USE_COMFYUI=1 a Z-Image picture renders in ComfyUI from
z_image_turbo_bf16.safetensors and qwen_3_4b.safetensors (ZIMAGE_UNET,
ZIMAGE_CLIP). No row listed them, so Manage models left 20.3 GB unexplained on
one machine (#531). They now belong to the Z-Image row's size and Remove; the
VAE is FLUX's too and stays out, and a file another installed model reads
stays on disk. Scratch files; nothing is downloaded.
"""
from types import SimpleNamespace

import pytest

from backend.services import comfyui_image_generator as cig
from backend.services import model_library as ml

MB = 1_000_000


def _file(path, size=2 * MB):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


@pytest.fixture
def comfy(monkeypatch, tmp_path):
    root = tmp_path / "comfy" / "models"
    monkeypatch.setattr(ml._registry(), "comfyui_models_dir", lambda: root)
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    return root


@pytest.fixture
def image_page(monkeypatch, tmp_path, comfy):
    """The image studio as _image_rows reads it: one offline Z-Image folder."""
    offline = tmp_path / "models" / "Tongyi-MAI--Z-Image-Turbo"
    _file(offline / "transformer.safetensors", 3 * MB)
    generator = SimpleNamespace(_user_file_entry=lambda model_id: None,
                                _get_model_path=lambda path: offline)
    monkeypatch.setattr(ml, "_image_generator", lambda: SimpleNamespace(image_generator=generator))
    monkeypatch.setattr("backend.api.batch_image_generation_api.image_models_payload", lambda batch: {
        "models": [{"id": ml.ZIMAGE_ROW, "name": "Z-Image Turbo", "is_downloaded": True, "size_gb": 32.9,
                    "path": "Tongyi-MAI/Z-Image-Turbo", "description": ""}],
        "unavailable_models": [], "adapters": [], "encoders": [], "editing": []})
    monkeypatch.setattr("backend.services.comfyui_image_generator._comfyui_loras_dir", lambda: comfy / "loras")
    return offline


def test_finds_the_files_in_the_new_and_the_old_folder_names(comfy):
    unet = _file(comfy / "unet" / cig.ZIMAGE_UNET)
    clip = _file(comfy / "text_encoders" / cig.ZIMAGE_CLIP)
    _file(comfy / "vae" / cig.ZIMAGE_VAE)

    assert ml._zimage_comfy_paths() == [unet, clip]


def test_nothing_when_comfyui_has_no_zimage(comfy):
    assert ml._zimage_comfy_paths() == []


def test_with_the_switch_off_the_files_are_left_alone(image_page, comfy, monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI")
    unet = _file(comfy / "diffusion_models" / cig.ZIMAGE_UNET)
    clip = _file(comfy / "text_encoders" / cig.ZIMAGE_CLIP)

    row = next(r for r in ml._image_rows() if r["id"] == ml.ZIMAGE_ROW)

    assert ml._delete_targets(row, [])["paths"] == [image_page]
    assert unet.exists() and clip.exists()


def test_the_zimage_row_reads_them_but_does_not_own_them(image_page, comfy):
    unet = _file(comfy / "diffusion_models" / cig.ZIMAGE_UNET)
    clip = _file(comfy / "text_encoders" / cig.ZIMAGE_CLIP)

    row = next(r for r in ml._image_rows() if r["id"] == ml.ZIMAGE_ROW)

    assert unet in row["_paths"] and clip in row["_paths"]
    assert row["_own"] == [image_page]


def test_remove_takes_them_and_keeps_one_another_model_reads(image_page, comfy, monkeypatch):
    unet = _file(comfy / "diffusion_models" / cig.ZIMAGE_UNET)
    clip = _file(comfy / "text_encoders" / cig.ZIMAGE_CLIP)
    zimage = next(r for r in ml._image_rows() if r["id"] == ml.ZIMAGE_ROW)
    other = ml._row("image", "lumina", "Lumina", installed=True, download_gb=1, tracker="image",
                    install_body={}, source={}, paths=[clip])

    plan = ml._delete_targets(zimage, [other])

    assert unet in plan["paths"] and image_page in plan["paths"]
    assert clip not in plan["paths"]
    assert plan["kept_for"] == ["Lumina"]

    alone = ml._delete_targets(zimage, [])
    assert clip in alone["paths"]
