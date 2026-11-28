"""ACE-Step 1.5 XL: an optional 4B DiT that is never a default and never listed yet.

Its weights go into ACE-Step 1.5's checkpoints folder and it runs on that model's
planner, text encoder, VAE and environment, so it counts as installed only when
ACE-Step 1.5 is, and Install refuses it until then. No network, GPU or
subprocess: downloads, the environment and ACE-Step itself are faked.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

from backend.services import audio_foundry_models as afm
from backend.tests.fixtures.model_files import write_model_file

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "audio_foundry"
XL = json.loads((PLUGIN / "backends" / "acestep15_xl_files.json").read_text())
V15 = json.loads((PLUGIN / "backends" / "acestep15_files.json").read_text())
XL_ID = "ace-step-1.5-xl"


def _entry(model_id: str = XL_ID):
    return next(e for e in afm.AUDIO_FOUNDRY_MODELS if e["id"] == model_id)


@pytest.fixture(autouse=True)
def _clean_state():
    afm.reset_download_state()
    yield
    afm.reset_download_state()


@pytest.fixture
def install_root(tmp_path, monkeypatch):
    monkeypatch.setattr(afm, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(afm, "PLUGIN_DIR", tmp_path / "plugin")
    return tmp_path


def _build_env(root: Path) -> None:
    venv = root / "plugin" / V15["environment"]
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").write_text("")
    (venv / ".acestep15-source").write_text(V15["source"]["commit"] + "\n")


def _place(root: Path, cat: dict) -> None:
    for name in cat["files"]:
        write_model_file(root / cat["local_dir"] / "checkpoints" / name)


def test_the_manifest_pins_the_xl_repo_into_the_15_checkpoints_folder():
    entry = _entry()
    assert entry["hf_repo"] == XL["hf_repo"] == "ACE-Step/acestep-v15-xl-turbo"
    assert entry["license"] == "MIT" and entry["group"] == "music"
    assert re.fullmatch(r"[0-9a-f]{40}", XL["hf_revision"])
    assert XL["hf_subdir"] == XL["dit"] == "acestep-v15-xl-turbo"
    files = afm.required_hub_files(entry)
    assert files == XL["files"] and all(f.startswith(XL["dit"] + "/") for f in files)
    assert not any(f.endswith(".py") for f in files), "model code comes from the pinned source"
    assert entry["probe_file"] in files
    # Same folder, environment, source pin, planner and text encoder as ACE-Step 1.5.
    for key in ("local_dir", "environment", "source", "planner", "text_encoder"):
        assert XL[key] == V15[key], key
    assert entry["environment_script"] == _entry("ace-step-1.5")["environment_script"]
    assert entry["requires"] == "ace-step-1.5"


def test_every_file_has_its_published_size_and_hash():
    details = XL["file_details"]
    assert list(details) == XL["files"]
    for name, d in details.items():
        assert isinstance(d["bytes"], int) and d["bytes"] > 0, name
        assert re.fullmatch(r"[0-9a-f]{64}", d["sha256"]), name
    shards = [n for n in details if n.endswith(".safetensors")]
    assert len(shards) == 4
    assert round(sum(d["bytes"] for d in details.values()) / 1024**3, 1) == _entry()["size_gb"]


def test_load_mode_and_vram_are_declared_in_data():
    assert XL["load"]["offload_to_cpu"] is True and XL["load"]["basis"]
    assert isinstance(XL["load"]["offload_dit_to_cpu"], bool)
    vram = XL["vram"]
    assert isinstance(vram["reserve_mb"], int) and 0 < vram["reserve_mb"] <= 16384
    assert vram["measured"] is None and vram["pending"]
    note = afm.vram_note(_entry())
    assert "estimate not yet measured" in note and vram["card"] in note
    # ACE-Step 1.5's measured note is unchanged.
    assert "measured on a" in afm.vram_note(_entry("ace-step-1.5"))


def test_xl_is_never_a_default_and_not_listed(install_root, monkeypatch):
    assert XL_ID not in afm.MUSIC_DEFAULT_ORDER
    assert afm.default_music_model(["ace-step", "ace-step-1.5", XL_ID]) == "ace-step-1.5"
    assert afm.default_music_model([XL_ID]) == afm.MUSIC_CATALOG_DEFAULT
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False, "enabled": False})
    monkeypatch.setattr(afm, "_minimax_row", lambda: {"id": afm.MINIMAX_MUSIC3_ID, "installed": False})
    _build_env(install_root)
    _place(install_root, V15)
    _place(install_root, XL)
    listing = afm.list_models()
    ids = [m["id"] for m in listing["models"]]
    assert XL_ID not in ids and "ace-step-1.5" in ids
    assert listing["defaults"]["music"] == "ace-step-1.5"
    assert afm.installed_default_music_model() == "ace-step-1.5"


def test_installed_only_with_15_and_its_own_weights(install_root):
    missing = afm.missing_parts(XL_ID)
    assert missing[0].startswith(V15["environment"])
    assert len(missing) == len(set(missing)), "the shared environment is listed once"
    assert set(V15["files"]) <= set(missing) and set(XL["files"]) <= set(missing)

    _build_env(install_root)
    _place(install_root, V15)
    assert afm.missing_parts(XL_ID) == XL["files"]
    assert afm.missing_parts("ace-step-1.5") == []

    _place(install_root, XL)
    assert afm.missing_parts(XL_ID) == []
    row = afm._hub_row(_entry())
    assert row["installed"] is True and row["optional"] is True and row["license"] == "MIT"


def test_install_is_refused_until_15_is_installed(install_root, monkeypatch):
    monkeypatch.setattr(afm.threading, "Thread",
                        lambda *a, **k: pytest.fail("no install thread before ACE-Step 1.5"))
    payload, status = afm.start_download(XL_ID)
    assert status == 400 and payload["needs_install"] == "ace-step-1.5"
    assert "ACE-Step 1.5" in payload["error"]
    assert afm._download_state["is_downloading"] is False


def test_install_downloads_the_pinned_revision_into_its_subfolder(install_root, monkeypatch):
    _build_env(install_root)
    _place(install_root, V15)
    calls = []
    monkeypatch.setattr(afm, "_dir_bytes", lambda d: 0)
    monkeypatch.setattr(afm, "build_model_environment",
                        lambda e: pytest.fail("ACE-Step 1.5's environment is reused"))

    def fake_snapshot(**kw):
        calls.append(kw)
        _place(install_root, XL)

    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    with afm._download_lock:
        afm._download_state.update({"epoch": 7, "is_downloading": True})
    afm._run_install(_entry(), 7)

    assert len(calls) == 1
    kw = calls[0]
    assert kw["repo_id"] == XL["hf_repo"] and kw["revision"] == XL["hf_revision"]
    ckpt = install_root / XL["local_dir"] / "checkpoints"
    assert kw["local_dir"] == str(ckpt / XL["hf_subdir"])
    assert afm._download_state["status"] == "completed"
    assert afm.missing_parts(XL_ID) == []


def _runner_with_fake_ace_step(monkeypatch, catalog: dict, tmp_path: Path):
    """The ACE-Step 1.5 runner with torch and acestep replaced; records each load mode."""
    spec = importlib.util.spec_from_file_location("run_acestep15_xl_test",
                                                  PLUGIN / "scripts" / "run_acestep15.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(runner, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(runner, "catalog", lambda: catalog)
    monkeypatch.setattr(runner, "_block_downloads", lambda: None)
    for name in catalog["files"]:
        write_model_file(tmp_path / catalog["local_dir"] / "checkpoints" / name)

    modes = []

    class Dit:
        def initialize_service(self, **kw):
            modes.append((kw["config_path"], kw["offload_to_cpu"], kw["offload_dit_to_cpu"]))
            return "ok", True

    class Lm:
        def initialize(self, **kw):
            return "ok", True

    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None)
    handler = types.ModuleType("acestep.handler")
    handler.AceStepHandler = Dit
    llm = types.ModuleType("acestep.llm_inference")
    llm.LLMHandler = Lm
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "acestep", types.ModuleType("acestep"))
    monkeypatch.setitem(sys.modules, "acestep.handler", handler)
    monkeypatch.setitem(sys.modules, "acestep.llm_inference", llm)
    for var in ("ACESTEP_PROJECT_ROOT", "ACESTEP_CHECKPOINTS_DIR", "HF_HUB_OFFLINE",
                "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK",
                "GRADIO_ANALYTICS_ENABLED"):
        monkeypatch.setenv(var, "")  # restored afterwards; the runner sets these
    return runner, modes


def test_the_runner_loads_xl_in_its_declared_mode(tmp_path, monkeypatch):
    runner, modes = _runner_with_fake_ace_step(monkeypatch, XL, tmp_path)
    assert runner._do_load() == {"ok": True}
    assert modes == [(XL["dit"], XL["load"]["offload_to_cpu"], XL["load"]["offload_dit_to_cpu"])]


def test_the_runner_still_loads_15_on_the_gpu_first(tmp_path, monkeypatch):
    assert "load" not in V15
    runner, modes = _runner_with_fake_ace_step(monkeypatch, V15, tmp_path)
    assert runner._do_load() == {"ok": True}
    assert modes == [(V15["dit"], False, False)]
