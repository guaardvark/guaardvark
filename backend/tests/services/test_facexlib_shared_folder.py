"""Where the facexlib face detector and parser are installed and checked.

The patched PuLID-FLUX node loads them from models/facedetection; with an
external ComfyUI that folder on the shared models volume is the only one the
backend and ComfyUI both see.
"""
from pathlib import Path

import pytest

from backend.plugins import plugin_manager
from backend.services import video_model_registry as registry

PATCH = Path(__file__).resolve().parents[3] / "plugins" / "comfyui" / "custom_nodes.patches" / "ComfyUI-PuLID-Flux.patch"


@pytest.fixture
def models(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "comfyui_models_dir", lambda: tmp_path / "models")
    return tmp_path / "models"


def _external(monkeypatch, on):
    monkeypatch.setattr(plugin_manager, "comfyui_is_external", lambda: on)


def _whole(path, name):
    entry = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x")
        f.truncate(entry["file_bytes"][name])


def _backend_has_facexlib(monkeypatch, tmp_path):
    """A stand-in facexlib package in the backend's environment."""
    import sys
    import types
    fake = types.ModuleType("facexlib")
    fake.__file__ = str(tmp_path / "site-packages" / "facexlib" / "__init__.py")
    monkeypatch.setitem(sys.modules, "facexlib", fake)
    return tmp_path / "site-packages" / "facexlib" / "weights"


def test_external_comfyui_uses_only_the_shared_folder(models, tmp_path, monkeypatch):
    """The backend's own facexlib folder is lost with the container and ComfyUI doesn't read it."""
    _backend_has_facexlib(monkeypatch, tmp_path)
    _external(monkeypatch, True)
    assert registry.facexlib_weight_dirs() == [models / "facedetection"]


def test_external_comfyui_pack_is_complete_from_the_shared_folder(models, monkeypatch):
    _external(monkeypatch, True)
    # facexlib and filterpy in the backend (test_pulid_backend_packages.py covers their absence).
    monkeypatch.setattr(registry, "_importable", lambda module: True)
    entry = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]
    assert registry.resolve_entry_dir(entry) == models / "facedetection"
    assert not registry.entry_files_present(entry)
    for name in entry["check_files"]:
        _whole(models / "facedetection" / name, name)
    assert registry.entry_files_present(entry)


def test_managed_comfyui_lists_the_shared_folder_first(models, tmp_path, monkeypatch):
    """The node reads models/facedetection there too, so installs land there first;
    the backend's own copy is still kept for its loaders."""
    own = _backend_has_facexlib(monkeypatch, tmp_path)
    _external(monkeypatch, False)
    assert registry.facexlib_weight_dirs() == [models / "facedetection", own]


def test_face_check_finds_the_detector_in_the_shared_folder(models, monkeypatch):
    from backend.services import face_reference
    _external(monkeypatch, True)
    name = face_reference.DETECTOR_FILE
    _whole(models / "facedetection" / name, name)
    assert face_reference.detector_path() == models / "facedetection" / name


def test_the_pulid_node_patch_loads_facexlib_from_models_facedetection():
    patch = PATCH.read_text()
    assert '+FACEXLIB_DIR = os.path.join(folder_paths.models_dir, "facedetection")' in patch
    assert "+            model_rootpath=FACEXLIB_DIR," in patch
    assert "+        face_helper.face_parse = init_parsing_model(model_name='bisenet', device=device, model_rootpath=FACEXLIB_DIR)" in patch


def test_an_install_reuses_a_whole_copy_from_another_facexlib_folder(models, tmp_path, monkeypatch):
    """An install upgraded from 3.8.0 keeps the face files in facexlib's package folders;
    Install links them into models/facedetection instead of fetching them again."""
    import urllib.request

    own = _backend_has_facexlib(monkeypatch, tmp_path)
    _external(monkeypatch, False)
    entry = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]
    for name in entry["check_files"]:
        _whole(own / name, name)
    # Upgraded before this change: the facexlib-face pack is not complete in the shared folder.
    assert not registry.entry_files_present(entry)

    def no_network(url, dst):
        raise AssertionError(f"downloaded {url} although a whole copy was on disk")

    monkeypatch.setattr(urllib.request, "urlretrieve", no_network)
    registry.download_entry_files(entry, registry.resolve_entry_dir(entry))
    for name in entry["check_files"]:
        assert (models / "facedetection" / name).stat().st_size == entry["file_bytes"][name]
    assert registry.entry_files_present(entry)


def test_a_cut_short_copy_elsewhere_is_not_reused(models, tmp_path, monkeypatch):
    import urllib.request

    own = _backend_has_facexlib(monkeypatch, tmp_path)
    _external(monkeypatch, False)
    entry = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]
    for name in entry["check_files"]:
        _whole(own / name, name)
    (own / "parsing_bisenet.pth").write_bytes(b"front part")
    fetched = []

    def fake_fetch(url, dst):
        fetched.append(url.rsplit("/", 1)[-1])
        _whole(Path(dst[:-len(".part")]), "parsing_bisenet.pth")
        Path(dst[:-len(".part")]).rename(dst)

    monkeypatch.setattr(urllib.request, "urlretrieve", fake_fetch)
    registry.download_entry_files(entry, registry.resolve_entry_dir(entry))
    assert fetched == ["parsing_bisenet.pth"]
