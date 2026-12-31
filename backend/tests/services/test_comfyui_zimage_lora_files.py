"""Z-Image LoRA files made loadable by ComfyUI (comfyui_zimage_lora): links,
renamed copies, renders racing for the same file, removal, and the intake check.

Files are small CPU tensors in tmp_path; nothing here reaches ComfyUI or a GPU.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from backend.services import comfyui_zimage_lora as z

torch = pytest.importorskip("torch")
safetensors_torch = pytest.importorskip("safetensors.torch")


def _pair(module, a="lora_A", b="lora_B"):
    return (f"{module}.{a}.weight", f"{module}.{b}.weight")


_KOHYA = list(_pair("lora_unet_layers_0_attention_to_q", "lora_down", "lora_up")) + \
    ["lora_unet_layers_0_attention_to_q.alpha"]


def _write(path, keys, meta=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    tensors = {k: torch.tensor(4.0) if k.endswith(".alpha") else torch.ones(4, 8) for k in keys}
    safetensors_torch.save_file(tensors, str(path), metadata=meta or {"format": "pt"})
    return str(path)


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    """tmp_path stands in for Guaardvark's model and Cast Library folders."""
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(tmp_path)])
    return tmp_path


@pytest.fixture
def loras(tmp_path):
    d = tmp_path / "loras"
    d.mkdir()
    return d


def test_a_file_comfyui_reads_is_linked_by_its_own_name(tmp_path, loras):
    src = _write(tmp_path / "cast" / "Sage_v1.safetensors", _pair("transformer.layers.0.attention.to_q"))
    assert z.comfy_lora_name(src, loras) == "Sage_v1.safetensors"
    assert (loras / "Sage_v1.safetensors").resolve() == (tmp_path / "cast" / "Sage_v1.safetensors").resolve()


def test_two_loras_sharing_a_filename_never_load_as_each_other(tmp_path, loras):
    a = _write(tmp_path / "a" / "pytorch_lora_weights.safetensors", _pair("transformer.layers.0.attention.to_q"))
    b = _write(tmp_path / "b" / "pytorch_lora_weights.safetensors", _pair("transformer.layers.1.attention.to_q"))
    name_a, name_b = z.comfy_lora_name(a, loras), z.comfy_lora_name(b, loras)
    assert name_a == "pytorch_lora_weights.safetensors" and name_b != name_a
    assert (loras / name_b).resolve() == (tmp_path / "b" / "pytorch_lora_weights.safetensors").resolve()
    assert z.comfy_lora_name(b, loras) == name_b


def test_a_kohya_file_gets_a_renamed_copy_that_is_reused(tmp_path, loras):
    src = _write(tmp_path / "hub" / "style.safetensors", _KOHYA)
    name = z.comfy_lora_name(src, loras)
    copy = loras / name
    assert name.startswith("style.comfyui-") and not copy.is_symlink()
    written = safetensors_torch.load_file(str(copy))
    assert set(written) == {"diffusion_model.layers.0.attention.to_q.lora_down.weight",
                            "diffusion_model.layers.0.attention.to_q.lora_up.weight",
                            "diffusion_model.layers.0.attention.to_q.alpha"}
    assert not z.plan_lora(z.read_header(copy)).needs_copy
    stamp = copy.stat().st_mtime_ns
    assert z.comfy_lora_name(src, loras) == name
    assert copy.stat().st_mtime_ns == stamp
    assert not list(loras.glob("*.part"))


def test_an_unplaceable_file_is_refused_as_an_invalid_request(tmp_path):
    from backend.services.job_types import RenderErrorKind, failure_kind

    src = _write(tmp_path / "flux.safetensors", _pair("transformer.single_transformer_blocks.0.attn.to_q"))
    with pytest.raises(RuntimeError) as err:
        z.comfy_lora_name(src, tmp_path)
    assert failure_kind(err.value.args[0]) == RenderErrorKind.INVALID_REQUEST
    assert "Can't use LoRA flux.safetensors on Z-Image in ComfyUI. None of its weights" in str(err.value)


def test_a_copy_with_nowhere_to_go_is_refused_with_a_plain_next_step(tmp_path):
    src = _write(tmp_path / "style.safetensors", _pair("lora_unet_layers_0_attention_to_q", "lora_down", "lora_up"))
    with pytest.raises(RuntimeError) as err:
        z.comfy_lora_name(src, None)
    assert "installed through Guaardvark" in str(err.value)
    assert "GUAARDVARK_COMFYUI_LORAS_DIR" not in str(err.value)


# ── renders racing for the same LoRA ─────────────────────────────────────────

def _race(fn, n=4):
    """Run ``fn`` on ``n`` threads released together; returns (results, errors)."""
    barrier = threading.Barrier(n)
    results, errors = [], []

    def run():
        barrier.wait()
        try:
            results.append(fn())
        except Exception as e:  # noqa: BLE001 — collected for the assertion
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results, errors


def test_renders_linking_the_same_lora_at_once_all_get_its_name(tmp_path):
    src = _write(tmp_path / "cast" / "Sage_v1.safetensors", _pair("transformer.layers.0.attention.to_q"))
    for trial in range(20):
        loras = tmp_path / f"loras{trial}"
        loras.mkdir()
        results, errors = _race(lambda: z.comfy_lora_name(src, loras))
        assert errors == []
        assert set(results) == {"Sage_v1.safetensors"}


def test_renders_copying_the_same_lora_at_once_get_one_whole_copy(tmp_path):
    src = _write(tmp_path / "hub" / "style.safetensors", _KOHYA)
    for trial in range(10):
        loras = tmp_path / f"loras{trial}"
        loras.mkdir()
        results, errors = _race(lambda: z.comfy_lora_name(src, loras))
        assert errors == []
        assert len(set(results)) == 1
        assert len(safetensors_torch.load_file(str(loras / results[0]))) == 3
        assert not list(loras.glob("*.part"))


def test_a_name_another_process_just_linked_counts_as_linked(tmp_path, loras, monkeypatch):
    """Another worker process can make the link between the check and the
    symlink call; that is the same file, so it is the name to load."""
    src = tmp_path / "cast" / "Sage_v1.safetensors"
    _write(src, _pair("transformer.layers.0.attention.to_q"))
    real_symlink = type(loras).symlink_to

    def other_process_first(self, to, *a, **kw):
        real_symlink(self, to, *a, **kw)
        raise FileExistsError(17, "File exists", str(self))

    monkeypatch.setattr(type(loras), "symlink_to", other_process_first)
    assert z.comfy_lora_name(str(src), loras) == "Sage_v1.safetensors"


# ── removal ──────────────────────────────────────────────────────────────────

def test_removing_a_lora_takes_its_links_and_copy_and_nothing_else(tmp_path, loras):
    linked = tmp_path / "a" / "pytorch_lora_weights.safetensors"
    _write(linked, _pair("transformer.layers.0.attention.to_q"))
    other = tmp_path / "b" / "pytorch_lora_weights.safetensors"
    _write(other, _pair("transformer.layers.1.attention.to_q"))
    copied = tmp_path / "hub" / "style.safetensors"
    _write(copied, _KOHYA)
    z.comfy_lora_name(str(other), loras)          # takes the plain name
    hashed = z.comfy_lora_name(str(linked), loras)
    copy = z.comfy_lora_name(str(copied), loras)
    keep = _write(loras / "someone_elses.safetensors", _pair("transformer.layers.2.attention.to_q"))

    assert z.remove_comfy_entries(linked, loras) == [str(loras / hashed)]
    assert z.remove_comfy_entries(copied, loras) == [str(loras / copy)]
    assert sorted(p.name for p in loras.iterdir()) == ["pytorch_lora_weights.safetensors",
                                                       "someone_elses.safetensors"]
    assert (loras / "pytorch_lora_weights.safetensors").resolve() == other.resolve()
    assert z.remove_comfy_entries(keep, loras) == []
    assert z.remove_comfy_entries(linked, None) == []


def test_deleting_a_user_lora_removes_what_comfyui_was_given(tmp_path, loras, monkeypatch):
    from backend.services import comfyui_image_generator as cig
    from backend.services import user_image_models as uim

    monkeypatch.setattr(uim, "_CATALOG_PATH_OVERRIDE", tmp_path / "user_image_models.json")
    monkeypatch.setattr(cig, "_comfyui_loras_dir", lambda: loras)
    gen = SimpleNamespace(models_dir=tmp_path / "sd", available_models={"zimage-turbo": "x"},
                          model_meta={}, hidden_models=set(),
                          license_fields=lambda _model_id: {}, commercial_block_reason=lambda _model_id: None)
    mid, _ = uim.add_user_model(gen, role="lora", family="zimage", hf_repo="x/y",
                                files=[{"src": "style.safetensors"}], name="Style")
    src = _write(gen.models_dir / mid / "style.safetensors", _KOHYA)
    copy = loras / z.comfy_lora_name(src, loras)

    result = uim.remove_user_model(gen, mid, delete_files=True)
    assert not copy.exists()
    assert str(copy) in result["deleted_paths"]
    assert not (gen.models_dir / mid).exists()


# ── the intake check under the flag ──────────────────────────────────────────

def test_intake_uses_comfyuis_rules_under_the_flag(tmp_path, loras, monkeypatch):
    from backend.services import comfyui_image_generator as cig
    from backend.services import user_image_models as uim

    monkeypatch.setattr(uim, "_CATALOG_PATH_OVERRIDE", tmp_path / "user_image_models.json")
    monkeypatch.setattr(cig, "_comfyui_loras_dir", lambda: loras)
    gen = SimpleNamespace(models_dir=tmp_path / "sd", available_models={"zimage-turbo": "x"},
                          model_meta={}, hidden_models=set(),
                          license_fields=lambda _model_id: {}, commercial_block_reason=lambda _model_id: None)

    def add(name, keys):
        mid, _ = uim.add_user_model(gen, role="lora", family="zimage", hf_repo=f"x/{name}",
                                    files=[{"src": f"{name}.safetensors"}], name=name)
        _write(gen.models_dir / mid / f"{name}.safetensors", keys)
        return mid

    lokr = add("lokr", ["diffusion_model.layers.0.attention.to_q.lokr_w1",
                        "diffusion_model.layers.0.attention.to_q.lokr_w2"])
    partial = add("partial", list(_pair("diffusion_model.layers.0.attention.to_q"))
                  + list(_pair("diffusion_model.layers.0.mystery_proj")))

    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    paths, _, err = uim.resolve_user_loras(gen, "zimage-turbo", [{"id": lokr}])
    assert err is None and len(paths) == 1
    paths, _, err = uim.resolve_user_loras(gen, "zimage-turbo", [{"id": partial}])
    assert paths == []
    assert err.startswith("Can't use LoRA partial on Z-Image in ComfyUI. 2 of its 4 weights")
    assert "Remove it" not in err

    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI")
    # The offline engine's own rules again: it does not load LoKr.
    assert uim.resolve_user_loras(gen, "zimage-turbo", [{"id": lokr}])[2] is not None


# ── files outside the library ───────────────────────────────────────────────

def test_a_lora_outside_the_library_is_neither_read_nor_linked(tmp_path, loras, monkeypatch):
    from backend.services.job_types import RenderErrorKind, failure_kind

    inside = tmp_path / "inside"
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(inside), str(loras)])
    outside = _write(tmp_path / "elsewhere" / "Sage_v1.safetensors", _pair("transformer.layers.0.attention.to_q"))
    sneaky = str(inside / ".." / "elsewhere" / "Sage_v1.safetensors")
    for path in (outside, sneaky):
        with pytest.raises(RuntimeError) as err:
            z.comfy_lora_name(path, loras)
        assert failure_kind(err.value.args[0]) == RenderErrorKind.INVALID_REQUEST
        assert "outside Guaardvark's model and Cast Library folders" in str(err.value)
        assert z.intake_problem(path, loras).startswith("The file is outside")
        assert z.remove_comfy_entries(path, loras) == []
    assert list(loras.iterdir()) == []


def test_a_bare_name_passes_through_for_comfyui_to_find(loras):
    assert z.comfy_lora_name("in_comfy_already.safetensors", loras) == "in_comfy_already.safetensors"
    assert z.intake_problem("in_comfy_already.safetensors", loras) is None
