"""The parts a small install leaves out: their Install gets the Python libraries before the model."""
import subprocess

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
        else:
            present.update(["sentence_transformers", "docling", "rapidocr"])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(addon_packages.importlib.util, "find_spec", find_spec)
    monkeypatch.setattr(addon_packages.subprocess, "run", run)
    return present, commands


@pytest.mark.parametrize("addon", sorted(addon_packages.ADDONS))
def test_every_part_has_its_lines_in_the_requirements(addon):
    names = addon_packages.ADDONS[addon].requirements
    specs = addon_packages._specs(names)
    assert len(specs) == len(names) and all(">=" in spec for spec in specs)


def test_install_gets_pytorch_first_and_then_the_libraries(machine):
    _, commands = machine
    addon_packages.install("reranker")
    assert "install_pytorch.sh" in commands[0][1]
    assert any(part.startswith("sentence-transformers>=") for part in commands[1])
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
