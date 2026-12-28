"""Guaardvark Chat's package list says what the full lists say, and has nothing heavy."""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
HEAVY = {"torch", "torchvision", "torchaudio", "transformers", "diffusers", "sentence-transformers", "docling",
         "accelerate", "scipy", "opencv-python", "onnxruntime", "playwright"}


def _lines(name):
    out = {}
    for line in (BACKEND / name).read_text(encoding="utf-8").splitlines():
        spec = line.split("#")[0].strip()
        if spec and not spec.startswith("-"):
            out[re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0].lower().replace("_", "-")] = spec
    return out


def test_versions_match_the_full_lists():
    full = {**_lines("requirements-base.txt"), **_lines("requirements.txt")}
    chat = _lines("requirements-chat.txt")
    assert {n: s for n, s in chat.items() if full.get(n) != s} == {}


def test_nothing_heavy_is_in_it():
    assert not HEAVY & set(_lines("requirements-chat.txt"))


def test_the_graphics_card_modules_load_without_pytorch(monkeypatch):
    import importlib
    import sys

    monkeypatch.setitem(sys.modules, "torch", None)
    for name in ("backend.cuda_config", "backend.services.hardware_service"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    cuda_config = importlib.import_module("backend.cuda_config")
    hardware = importlib.import_module("backend.services.hardware_service")

    assert cuda_config.configure_cuda_optimizations(verbose=False) == {"cuda_available": False}
    assert cuda_config.get_gpu_memory_info() is None
    assert hardware.HardwareService.get_system_capabilities()["device_type"] == "cpu"


def test_studio_plugins_and_extensions_are_left_out(monkeypatch, tmp_path):
    from backend import extensions
    from backend.plugins.plugin_registry import PluginRegistry

    plugins_dir = BACKEND.parent / "plugins"
    studio_ext = tmp_path / extensions.PACKAGE / "studio_tool"
    studio_ext.mkdir(parents=True)
    (studio_ext / extensions.MANIFEST).write_text('{"id": "studio_tool", "studio_only": true}', encoding="utf-8")

    def offered():
        found = {e.id for e in extensions.discover(tmp_path)}
        return found, set(PluginRegistry(plugins_dir)._plugins)

    monkeypatch.delenv("GUAARDVARK_INSTALL_SET", raising=False)
    monkeypatch.delenv(extensions.EXTENSIONS_ENV, raising=False)
    exts, plugins = offered()
    assert "studio_tool" in exts and {"comfyui", "ollama"} <= plugins

    monkeypatch.setenv("GUAARDVARK_INSTALL_SET", "chat")
    exts, plugins = offered()
    assert "studio_tool" not in exts
    assert plugins == {"discord", "ollama", "remote_access"}
