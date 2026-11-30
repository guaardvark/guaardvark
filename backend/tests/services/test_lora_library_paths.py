"""LoRA paths a request names stay inside Guaardvark's model and Cast Library
folders: the shared check, and the places that read or link the file
(ComfyUI's LoRA folder link, the ComfyUI still render, the offline loader)."""
import pytest

try:
    from backend.services import comfyui_image_generator as cig
    from backend.services import comfyui_zimage_lora as z
    from backend.services import lora_library_paths as llp
    from backend.services.job_types import RenderErrorKind, failure_kind
except Exception:  # pragma: no cover - import guard mirrors sibling tests
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def library(tmp_path, monkeypatch):
    """tmp_path/library stands in for Guaardvark's model and Cast Library folders;
    tmp_path/elsewhere is any other folder on the box."""
    lib = tmp_path / "library"
    (lib / "training" / "loras").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    loras = tmp_path / "comfy_loras"
    loras.mkdir()
    monkeypatch.setattr(
        z, "_library_roots", lambda loras_dir: [str(lib)] + ([str(loras_dir)] if loras_dir else []),
    )
    monkeypatch.setenv("GUAARDVARK_COMFYUI_LORAS_DIR", str(loras))
    return lib


def _file(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _refused_paths(tmp_path, lib):
    outside = _file(tmp_path / "elsewhere" / "Sage_v1.safetensors")
    traversal = str(lib / "training" / ".." / ".." / "elsewhere" / "Sage_v1.safetensors")
    link_out = lib / "training" / "loras" / "linked.safetensors"
    link_out.symlink_to(outside)
    return {
        "outside": str(outside),
        "traversal": traversal,
        "system file": "/etc/hostname",
        "symlink pointing outside": str(link_out),
    }


# ── the shared check ────────────────────────────────────────────────────────

def test_paths_outside_the_library_are_refused(tmp_path, library):
    loras = tmp_path / "comfy_loras"
    for label, path in _refused_paths(tmp_path, library).items():
        assert llp.library_lora_file(path, loras) is None, label
        problem = llp.lora_path_problem(path, loras)
        assert problem and "outside Guaardvark's model and Cast Library folders" in problem, label
        with pytest.raises(llp.LoraOutsideLibrary):
            llp.require_library_loras([path], loras)


def test_library_files_and_bare_names_are_allowed(tmp_path, library):
    loras = tmp_path / "comfy_loras"
    inside = _file(library / "training" / "loras" / "subject_3_v2.safetensors")
    link_in = library / "training" / "loras" / "alias.safetensors"
    link_in.symlink_to(inside)
    for path in (str(inside), str(link_in), str(loras / "added.safetensors")):
        assert llp.lora_path_problem(path, loras) is None, path
    assert llp.library_lora_file(str(inside), loras) == inside
    assert llp.lora_path_problem("in_comfy_already.safetensors", loras) is None
    assert llp.lora_path_problem("", loras) is None
    llp.require_library_loras([str(inside), "in_comfy_already.safetensors"], loras)


def test_a_library_folder_reached_through_its_resolved_path_still_counts(tmp_path, monkeypatch):
    real = tmp_path / "disk2" / "storage"
    (real / "training" / "loras").mkdir(parents=True)
    link = tmp_path / "storage"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(link)])
    f = _file(real / "training" / "loras" / "x.safetensors")
    assert llp.lora_path_problem(str(link / "training" / "loras" / "x.safetensors"), None) is None
    assert llp.lora_path_problem(str(f), None) is None


# ── ensure_lora_in_comfyui: the link into ComfyUI's LoRA folder ─────────────

def test_ensure_lora_never_links_a_file_outside_the_library(tmp_path, library, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    loras = tmp_path / "comfy_loras"
    for label, path in _refused_paths(tmp_path, library).items():
        assert cig.ensure_lora_in_comfyui(path) is False, label
    assert list(loras.iterdir()) == []


def test_ensure_lora_links_a_library_file_and_finds_a_bare_name(tmp_path, library, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    loras = tmp_path / "comfy_loras"
    inside = _file(library / "training" / "loras" / "subject_3_v2.safetensors")
    assert cig.ensure_lora_in_comfyui(str(inside)) is True
    assert (loras / inside.name).resolve() == inside.resolve()
    assert cig.ensure_lora_in_comfyui(inside.name) is True
    assert cig.ensure_lora_in_comfyui("not_there.safetensors") is False


# ── ComfyUI still render ────────────────────────────────────────────────────

def test_comfyui_render_refuses_before_reading_a_file_outside_the_library(tmp_path, library, monkeypatch):
    gen = cig.ComfyUIImageGenerator(comfy_url="http://127.0.0.1:9")
    monkeypatch.setattr(gen, "_require_up", lambda message: None)

    def _no_preflight(*a, **k):
        raise AssertionError("preflight must not run for a refused LoRA")

    monkeypatch.setattr(gen, "_preflight_loras", _no_preflight)
    for label, path in _refused_paths(tmp_path, library).items():
        with pytest.raises(RuntimeError) as err:
            gen.generate_image(prompt="p", loras=[path], output_path=str(tmp_path / "o.png"), model="sdxl")
        assert failure_kind(err.value.args[0]) == RenderErrorKind.INVALID_REQUEST, label
        assert "outside Guaardvark's model and Cast Library folders" in str(err.value), label


def test_comfyui_render_passes_library_and_bare_loras_on(tmp_path, library, monkeypatch):
    gen = cig.ComfyUIImageGenerator(comfy_url="http://127.0.0.1:9")
    monkeypatch.setattr(gen, "_require_up", lambda message: None)
    seen = []

    class _Stop(Exception):
        pass

    def _preflight(paths, link=True):
        seen.extend(paths)
        raise _Stop

    monkeypatch.setattr(gen, "_preflight_loras", _preflight)
    inside = str(_file(library / "training" / "loras" / "subject_3_v2.safetensors"))
    with pytest.raises(_Stop):
        gen.generate_image(
            prompt="p", loras=[inside, "in_comfy.safetensors"],
            output_path=str(tmp_path / "o.png"), model="sdxl",
        )
    assert seen == [inside, "in_comfy.safetensors"]


# ── offline loader ──────────────────────────────────────────────────────────

def test_offline_loader_refuses_a_file_outside_the_library(tmp_path, library, monkeypatch):
    from backend.services import offline_image_generator as oig

    opened = []
    monkeypatch.setattr("backend.utils.model_file_integrity.file_incomplete", lambda p: opened.append(p))
    gen = object.__new__(oig.OfflineImageGenerator)
    for label, path in _refused_paths(tmp_path, library).items():
        with pytest.raises(RuntimeError, match="outside Guaardvark's model and Cast Library folders"):
            gen._load_lora_stack("zimage", "Z-Image", [path], 1.0, [], [])
    assert opened == []


def test_offline_loader_still_reads_a_library_file(tmp_path, library, monkeypatch):
    from backend.services import offline_image_generator as oig

    class _Stop(Exception):
        pass

    def _incomplete(p):
        raise _Stop(str(p))

    monkeypatch.setattr("backend.utils.model_file_integrity.file_incomplete", _incomplete)
    gen = object.__new__(oig.OfflineImageGenerator)
    inside = _file(library / "training" / "loras" / "subject_3_v2.safetensors")
    with pytest.raises(_Stop) as err:
        gen._load_lora_stack("zimage", "Z-Image", [str(inside)], 1.0, [], [])
    assert str(err.value) == str(inside)
    # A bare name is not a file the offline engine can find; it is refused by name
    # rather than skipped, so the render does not come back without it.
    with pytest.raises(RuntimeError, match="LoRA only_a_name.safetensors is missing"):
        gen._load_lora_stack("zimage", "Z-Image", ["only_a_name.safetensors"], 1.0, [], [])
