"""A file spec's also_link target counts as one of the entry's files (#548).

LTXVAudioVAELoader lists models/checkpoints/, the LTX audio VAE lives in
models/vae/. An entry whose vae/ copy is there but whose checkpoints/ copy is
not was reported ready, Install skipped it, and the render failed. Scratch
models folder; nothing is downloaded.
"""

from __future__ import annotations

import json
import os
import struct

import pytest

from backend.services import comfyui_video_generator as cvg
from backend.services import video_model_registry as vmr

AUDIO = "ltx25-audio-vae"
NAME = "ltx-2.5-audio-vae-bf16.safetensors"


def _safetensors(path):
    """A tiny whole safetensors file (one F32 value)."""
    header = json.dumps({"t": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0\0\0")
    return path


@pytest.fixture
def models(monkeypatch, tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(vmr, "comfyui_models_dir", lambda: root)
    return root


def _no_download(*args, **kwargs):
    raise AssertionError("a file already on disk must not be fetched again")


def test_every_also_link_in_the_registry_is_counted(models):
    for eid, entry in vmr.VIDEO_MODEL_REGISTRY.items():
        links = [s["also_link"] for s in entry.get("files", []) if s.get("also_link")]
        if entry.get("dest") == "hf_cache" or not links:
            continue
        names = [name for name, _ in vmr._entry_file_paths(entry)]
        for spec in entry["files"]:
            if spec.get("also_link"):
                assert f"{spec['also_link']}/{os.path.basename(spec['dst'])}" in names, eid


def test_the_vae_copy_alone_is_not_ready(models):
    _safetensors(models / "vae" / NAME)

    assert vmr.is_model_installed(AUDIO) is False
    assert f"{AUDIO}:checkpoints/{NAME}" in vmr.missing_plan_files(AUDIO)


def test_both_copies_are_ready(models):
    _safetensors(models / "vae" / NAME)
    _safetensors(models / "checkpoints" / NAME)

    assert vmr.is_model_installed(AUDIO) is True
    assert vmr.missing_plan_files(AUDIO) == []


def test_install_links_a_file_that_is_already_present(models, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", _no_download)
    vae = _safetensors(models / "vae" / NAME)
    entry = vmr.VIDEO_MODEL_REGISTRY[AUDIO]

    vmr.download_entry_files(entry, vmr.resolve_entry_dir(entry))

    link = models / "checkpoints" / NAME
    assert link.is_file() and not link.is_symlink()
    assert os.stat(link).st_ino == os.stat(vae).st_ino
    assert vmr.is_model_installed(AUDIO) is True


def test_install_replaces_a_symlink_this_machine_cannot_follow(models, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", _no_download)
    _safetensors(models / "vae" / NAME)
    dangling = models / "checkpoints" / NAME
    dangling.parent.mkdir()
    dangling.symlink_to("/nowhere/on/this/machine/" + NAME)
    assert vmr.is_model_installed(AUDIO) is False
    entry = vmr.VIDEO_MODEL_REGISTRY[AUDIO]

    vmr.download_entry_files(entry, vmr.resolve_entry_dir(entry))

    assert not dangling.is_symlink() and dangling.is_file()
    assert vmr.is_model_installed(AUDIO) is True


def test_a_render_check_links_a_present_file_without_fetching(models, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", _no_download)
    vae = _safetensors(models / "vae" / NAME)

    vmr.link_present_also_links("ltx25-distilled-int8")

    link = models / "checkpoints" / NAME
    assert os.stat(link).st_ino == os.stat(vae).st_ino
    assert vmr.is_model_installed(AUDIO) is True


def test_a_render_check_leaves_a_missing_file_missing(models):
    vmr.link_present_also_links("ltx25-distilled-int8")

    assert not (models / "checkpoints" / NAME).exists()


def test_preflight_places_the_links_before_it_checks(monkeypatch):
    seen = []
    monkeypatch.setattr(vmr, "link_present_also_links", seen.append)
    vmr.preflight_video_model("ltx25-distilled-int8")

    assert seen == ["ltx25-distilled-int8"]


# ---- the refusal ---------------------------------------------------------------

def test_with_an_external_comfyui_the_refusal_says_where_the_copy_goes(monkeypatch):
    monkeypatch.setattr(vmr, "_comfyui_external", lambda: True)
    text = cvg.ComfyUIVideoGenerator._ltx25_missing_message([f"checkpoints/{NAME}"])

    assert f"models/vae/{NAME} at models/checkpoints/{NAME}" in text
    assert "Install" in text
    assert "plugin start" not in text


def test_with_a_managed_comfyui_the_refusal_still_names_the_plugin_start_link(monkeypatch):
    monkeypatch.setattr(vmr, "_comfyui_external", lambda: False)
    text = cvg.ComfyUIVideoGenerator._ltx25_missing_message([f"checkpoints/{NAME}"])

    assert "plugin start" in text


def test_other_missing_files_get_no_audio_vae_sentence(monkeypatch):
    monkeypatch.setattr(vmr, "_comfyui_external", lambda: True)
    text = cvg.ComfyUIVideoGenerator._ltx25_missing_message(["diffusion_models/x.safetensors"])

    assert "audio VAE" not in text
    assert "diffusion_models/x.safetensors" in text
