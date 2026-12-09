"""With an external ComfyUI, PuLID's Install puts facexlib and filterpy into the backend (issue #345).

The face check before a PuLID render imports facexlib. A local ComfyUI lends the
backend its Python for it; an external one cannot. The facexlib-face entry then
counts as installed only once both packages import in the backend, and its
Install pip-installs them pinned, hash-checked and with --no-deps.
pip, the network and ComfyUI are faked.
"""
from types import SimpleNamespace

import pytest

from backend.plugins import plugin_manager
from backend.services import video_model_registry as registry

ENTRY = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Weights whole in models/facedetection; packages and pip faked."""
    models = tmp_path / "models"
    monkeypatch.setattr(registry, "comfyui_models_dir", lambda: models)
    for name in ENTRY["check_files"]:
        path = models / "facedetection" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x")
            f.truncate(ENTRY["file_bytes"][name])
    state = SimpleNamespace(installed=set(), pip_calls=[], pip_rc=0, external=True)
    monkeypatch.setattr(plugin_manager, "comfyui_is_external", lambda: state.external)
    monkeypatch.setattr(registry, "_importable", lambda module: module in state.installed)
    monkeypatch.setattr(registry.na, "require_mode", lambda *a, **k: None)
    monkeypatch.setattr(registry, "require_entry_network", lambda entry: None)

    def fake_run(cmd, **kwargs):
        lines = open(cmd[cmd.index("-r") + 1]).read().splitlines()
        state.pip_calls.append((cmd, lines))
        if state.pip_rc == 0:
            state.installed.update(line.split("==")[0] for line in lines)
        return SimpleNamespace(returncode=state.pip_rc, stdout="", stderr="ERROR: no matching distribution")

    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    return state


def test_external_comfyui_without_the_packages_is_not_installed(box):
    assert not registry.entry_files_present(ENTRY)
    missing = registry.missing_plan_files("facexlib-face")
    assert missing == [
        "facexlib-face:facexlib (Python package in the backend)",
        "facexlib-face:filterpy (Python package in the backend)",
    ]


def test_install_adds_both_pinned_with_hashes_and_no_deps(box):
    registry.download_entry_files(ENTRY, registry.resolve_entry_dir(ENTRY))
    (cmd, lines), = box.pip_calls
    assert cmd[1:4] == ["-m", "pip", "install"]
    assert "--no-deps" in cmd and "--require-hashes" in cmd
    assert [line.split(" ")[0] for line in lines] == ["facexlib==0.3.0", "filterpy==1.4.5"]
    assert all("--hash=sha256:" in line for line in lines)
    assert registry.entry_files_present(ENTRY)


def test_install_adds_only_what_is_missing(box):
    box.installed.add("facexlib")
    registry.install_backend_packages(ENTRY)
    (_, lines), = box.pip_calls
    assert [line.split(" ")[0] for line in lines] == ["filterpy==1.4.5"]


def test_a_failed_pip_fails_the_install_and_names_the_packages(box):
    box.pip_rc = 1
    with pytest.raises(RuntimeError, match="facexlib, filterpy into the backend"):
        registry.install_backend_packages(ENTRY)


def test_a_local_comfyui_keeps_working_as_before(box):
    box.external = False
    assert registry.missing_backend_packages(ENTRY) == []
    registry.install_backend_packages(ENTRY)
    assert box.pip_calls == []


def test_the_face_check_says_what_to_do_with_an_external_comfyui(box):
    from backend.services import face_reference
    with pytest.raises(face_reference.FaceCheckUnavailable, match="Install the PuLID-FLUX pack again"):
        face_reference._detect_in_comfyui("/nowhere.png")
