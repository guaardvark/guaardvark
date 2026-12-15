"""LoRAs moved into an external ComfyUI's LoRA folder (#544).

With GUAARDVARK_COMFYUI_EXTERNAL=1 ComfyUI runs in its own container and sees
only its models folder, so a link from there into Guaardvark's data folder
dangles for it. The LoRA is moved there once and its old path becomes a link.

Files are small CPU tensors in tmp_path; nothing here reaches ComfyUI or a GPU.
"""
from __future__ import annotations

import os

import pytest

from backend.services import comfyui_zimage_lora as z

torch = pytest.importorskip("torch")
safetensors_torch = pytest.importorskip("safetensors.torch")

_KEYS = ("transformer.layers.0.attention.to_q.lora_A.weight",
         "transformer.layers.0.attention.to_q.lora_B.weight")


def _write(path, fill=1.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    safetensors_torch.save_file({k: torch.full((4, 8), fill) for k in _KEYS}, str(path))
    return path


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    """tmp_path stands in for Guaardvark's model and Cast Library folders."""
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(tmp_path)])
    return tmp_path


@pytest.fixture
def external(monkeypatch):
    # The switch is read from the profile's env file when there is one, so the
    # test sets the answer rather than an environment variable.
    monkeypatch.setattr(z, "_comfyui_external", lambda: True)


@pytest.fixture
def loras(tmp_path):
    d = tmp_path / "comfy" / "loras"
    d.mkdir(parents=True)
    return d


def test_external_comfyui_gets_the_file_and_the_old_path_links_to_it(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    data = src.read_bytes()

    assert z.comfy_lora_name(str(src), loras) == "Sage_v1.safetensors"

    moved = loras / "Sage_v1.safetensors"
    assert moved.is_file() and not moved.is_symlink()
    assert moved.read_bytes() == data
    assert src.is_symlink() and src.resolve() == moved.resolve()
    assert not [p.name for p in loras.iterdir() if p.name.startswith(".")]


def test_a_second_claim_finds_the_moved_file_and_adds_no_hashed_name(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    first = z.comfy_lora_name(str(src), loras)
    # Another file now holds the plain name elsewhere in the library: the moved
    # original must still load by its own name.
    _write(tmp_path / "other" / "Sage_v1.safetensors", fill=2.0)

    assert z.comfy_lora_name(str(src), loras) == first
    assert sorted(p.name for p in loras.iterdir()) == ["Sage_v1.safetensors"]


def test_both_call_sites_place_the_file_the_same_way(tmp_path, loras, external, monkeypatch):
    from backend.services import comfyui_image_generator as cig
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    monkeypatch.setenv("GUAARDVARK_COMFYUI_LORAS_DIR", str(loras))
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")

    assert cig.ensure_lora_in_comfyui(str(src)) is True
    assert (loras / "Sage_v1.safetensors").is_file() and src.is_symlink()
    # The render's own lookup then takes the moved file as it is.
    assert z.comfy_lora_name(str(src), loras) == "Sage_v1.safetensors"
    assert cig.ensure_lora_in_comfyui(str(src)) is True
    assert sorted(p.name for p in loras.iterdir()) == ["Sage_v1.safetensors"]


def test_without_the_shared_volume_the_render_names_the_missing_path(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    z.comfy_lora_name(str(src), loras)
    (loras / "Sage_v1.safetensors").unlink()  # the volume is not mounted

    problem = z.moved_lora_problem(str(src))
    assert problem and str(loras / "Sage_v1.safetensors") in problem
    with pytest.raises(RuntimeError) as e:
        z.comfy_lora_name(str(src), loras)
    assert "not there" in str(e.value.args[0])
    assert str(loras) in str(e.value.args[0])


def test_a_dangling_link_outside_the_library_is_not_read(tmp_path, loras, external, monkeypatch):
    elsewhere = tmp_path.parent / f"{tmp_path.name}-elsewhere"
    elsewhere.mkdir()
    link = elsewhere / "Sage_v1.safetensors"
    link.symlink_to(loras / "gone.safetensors")
    read = []
    monkeypatch.setattr(z.os, "readlink", lambda p: read.append(p) or "x")
    assert z.moved_lora_problem(str(link)) is None
    assert read == []


def test_the_render_preflight_refuses_with_that_sentence(tmp_path, loras, external, monkeypatch):
    from backend.services import comfyui_image_generator as cig
    monkeypatch.setenv("GUAARDVARK_COMFYUI_LORAS_DIR", str(loras))
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    z.comfy_lora_name(str(src), loras)
    (loras / "Sage_v1.safetensors").unlink()

    gen = cig.ComfyUIImageGenerator.__new__(cig.ComfyUIImageGenerator)
    with pytest.raises(RuntimeError) as e:
        gen._preflight_loras([str(src)])
    assert "is not there" in str(e.value.args[0])


def test_a_move_cut_short_is_finished_by_the_next_claim(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    # The file reached ComfyUI's folder, the link did not replace the original.
    (loras / "Sage_v1.safetensors").write_bytes(src.read_bytes())

    assert z.comfy_lora_name(str(src), loras) == "Sage_v1.safetensors"
    assert src.is_symlink() and src.resolve() == (loras / "Sage_v1.safetensors").resolve()


def test_a_different_file_under_the_name_is_left_alone(tmp_path, loras, external):
    _write(loras / "Sage_v1.safetensors", fill=3.0)
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")

    name = z.comfy_lora_name(str(src), loras)

    assert name != "Sage_v1.safetensors"
    assert safetensors_torch.load_file(str(loras / "Sage_v1.safetensors"))[_KEYS[0]][0, 0] == 3.0
    assert src.is_symlink() and src.resolve() == (loras / name).resolve()


def test_deleting_removes_the_moved_file_not_just_the_link(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")
    z.comfy_lora_name(str(src), loras)

    removed = z.remove_comfy_entries(str(src), loras)

    assert str(loras / "Sage_v1.safetensors") in removed
    assert not (loras / "Sage_v1.safetensors").exists()
    assert not os.path.lexists(src)


def test_deleting_a_moved_lora_also_removes_its_renamed_copy(tmp_path, loras, external):
    # Kohya names need a renamed copy for the Z-Image graph. The copy's name
    # hashes the moved file, so it has to be named before the release.
    kohya = {"lora_unet_layers_0_attention_to_q.lora_down.weight": torch.ones(4, 8),
             "lora_unet_layers_0_attention_to_q.lora_up.weight": torch.ones(8, 4),
             "lora_unet_layers_0_attention_to_q.alpha": torch.tensor(4.0)}
    src = tmp_path / "training" / "loras" / "Sage_v1.safetensors"
    src.parent.mkdir(parents=True)
    safetensors_torch.save_file(kohya, str(src), metadata={"format": "pt"})
    z.place_in_loras_dir(src, loras)            # moved, as a FLUX/SDXL render does
    copy_name = z.comfy_lora_name(str(src), loras)  # then a Z-Image render copies it
    assert copy_name != "Sage_v1.safetensors" and (loras / copy_name).is_file()

    removed = z.remove_comfy_entries(str(src), loras)

    assert str(loras / copy_name) in removed
    assert sorted(os.listdir(loras)) == []
    assert not os.path.lexists(src)


def test_writing_a_new_file_under_the_name_releases_the_moved_one(tmp_path, loras, external):
    src = _write(tmp_path / "training" / "loras" / "subject_1_imported_v2.safetensors")
    z.comfy_lora_name(str(src), loras)

    z.release_moved_lora(src, loras)
    _write(src, fill=5.0)

    assert not (loras / "subject_1_imported_v2.safetensors").exists()
    assert z.comfy_lora_name(str(src), loras) == "subject_1_imported_v2.safetensors"
    moved = loras / "subject_1_imported_v2.safetensors"
    assert safetensors_torch.load_file(str(moved))[_KEYS[0]][0, 0] == 5.0


def test_an_internal_comfyui_still_gets_a_link(tmp_path, loras, monkeypatch):
    monkeypatch.setattr(z, "_comfyui_external", lambda: False)
    src = _write(tmp_path / "training" / "loras" / "Sage_v1.safetensors")

    assert z.comfy_lora_name(str(src), loras) == "Sage_v1.safetensors"

    assert (loras / "Sage_v1.safetensors").is_symlink()
    assert src.is_file() and not src.is_symlink()
    assert z.release_moved_lora(src, loras) == []
