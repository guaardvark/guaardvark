"""The parts a small install leaves out: their Install gets the Python libraries before the model."""
import re
import subprocess
import sys

import pytest

from backend.utils import addon_packages, docling_loader, reranker


@pytest.fixture
def machine(monkeypatch):
    """A Python with nothing of the parts; running a command makes the modules it installs findable."""
    present, commands = set(), []

    def find_spec(name, *args):
        return object() if name in present else None

    def run(command, **kwargs):
        commands.append(command)
        if "install_pytorch.sh" in command[1]:
            present.add("torch")
        elif command[1] == "-m":
            present.update(["sentence_transformers", "docling", "rapidocr", "onnxruntime"])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(addon_packages.importlib.util, "find_spec", find_spec)
    monkeypatch.setattr(addon_packages.subprocess, "run", run)
    return present, commands


@pytest.mark.parametrize("addon", sorted(addon_packages.ADDONS))
def test_every_part_has_its_lines_in_the_requirements(addon):
    names = addon_packages.ADDONS[addon].requirements
    specs = addon_packages._specs(names)
    assert len(specs) == len(names) and all(re.search("[>=]=", spec) for spec in specs)


def test_install_gets_pytorch_first_and_then_the_libraries(machine):
    _, commands = machine
    addon_packages.install("reranker")
    assert "install_pytorch.sh" in commands[0][1]
    assert any(part.startswith("sentence-transformers>=") for part in commands[1])
    assert commands[2][1] == "-c"  # loaded once, to see that it works
    assert addon_packages.missing("reranker") == [] and addon_packages.size_gb("reranker") == 0


def test_nothing_runs_where_nothing_is_missing(machine):
    present, commands = machine
    present.update(["torch", "sentence_transformers"])
    addon_packages.install("reranker")
    assert commands == []


def test_a_failed_download_says_why(machine, monkeypatch):
    monkeypatch.setattr(addon_packages.subprocess, "run", lambda command, **k: subprocess.CompletedProcess(
        command, 1, "", "ERROR: No space left on device\n"))
    with pytest.raises(RuntimeError, match="PyTorch: ERROR: No space left on device"):
        addon_packages.install("docling")


def test_a_part_that_does_not_load_is_not_called_installed(machine, monkeypatch):
    run = addon_packages.subprocess.run

    def no_gl(command, **kwargs):
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 1, "", "ImportError: libGL.so.1: cannot open shared object file")
        return run(command, **kwargs)

    monkeypatch.setattr(addon_packages.subprocess, "run", no_gl)
    with pytest.raises(RuntimeError, match="libGL.so.1"):
        addon_packages.install("docling")


def test_a_graphics_card_makes_the_download_larger(machine, monkeypatch):
    monkeypatch.setattr(addon_packages.shutil, "which", lambda name: None)
    small = addon_packages.size_gb("reranker")
    monkeypatch.setattr(addon_packages.shutil, "which", lambda name: "/usr/bin/" + name)
    assert addon_packages.size_gb("reranker") > small + 2


def test_a_model_without_its_libraries_is_not_installed(machine, monkeypatch):
    present, _ = machine
    monkeypatch.setattr(reranker, "_local_snapshot", lambda name: "/models/here")
    monkeypatch.setattr(docling_loader, "_own_artifacts_path", lambda: None)
    assert reranker.is_installed() is False and docling_loader.is_installed() is False
    with_libraries = reranker.install_status()
    present.update(["torch", "sentence_transformers"])
    assert reranker.is_installed() is True
    alone = reranker.install_status()
    assert alone["libraries_gb"] == 0
    assert with_libraries["size_gb"] == pytest.approx(alone["size_gb"] + with_libraries["libraries_gb"], abs=0.06)


@pytest.mark.parametrize("module", ["reranker", "docling_loader"])
def test_a_small_install_gets_the_libraries_before_anything_uses_them(module, monkeypatch):
    """huggingface_hub comes with the libraries: needing it first ended the install thread and left it at 0%."""
    import importlib
    part = importlib.import_module(f"backend.utils.{module}")
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    asked = []

    def refuse(addon):
        asked.append(addon)
        raise RuntimeError("no room on the disk")

    monkeypatch.setattr(part.addon_packages, "install", refuse)
    monkeypatch.setitem(part._install, "state", "running")
    part._run_install(*(["some/model"] if module == "reranker" else []))
    assert asked and part._install["state"] == "failed" and "no room on the disk" in part._install["error"]


@pytest.mark.parametrize("install_set, gpu, offered", [("chat", False, False), ("chat", True, True), ("full", False, True)])
def test_the_reranker_is_left_out_where_it_would_hold_up_every_answer(install_set, gpu, offered, monkeypatch):
    from backend.services import gpu_resource_coordinator
    monkeypatch.setenv("GUAARDVARK_INSTALL_SET", install_set)
    monkeypatch.setattr(gpu_resource_coordinator, "has_gpu", lambda: gpu)
    monkeypatch.setattr(reranker, "_get_model", lambda: None)
    assert reranker.install_status()["offered"] is offered
    found = [{"text": "one"}, {"text": "two"}]
    kept, info = reranker.rerank("a question", found)
    assert kept == found and ("graphics card" in info["reason"]) is not offered
